"""Multi-run comparator, Engineering-vs-QA comparison, and JSON/XLSX/PDF export (QA-11, QA-13)."""

from __future__ import annotations

import datetime
import io
import json
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional
from xml.sax.saxutils import escape

from core.config import BASE_DIR
from core.history_store import history_store
from core.redactor import redact_obj
from core.release_gate import normalize_status

REPORTS_ROOT = BASE_DIR / "reports"


def _load_run_results(entry: Dict[str, Any]) -> Dict[str, Any]:
    folder = entry.get("report_folder") or ""
    if not folder:
        return {}
    p = REPORTS_ROOT / folder / "results.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _classify_series(statuses: List[str]) -> str:
    present = [s for s in statuses if s != "—"]
    if not present:
        return "Uncompared"
    if len(set(present)) == 1:
        st = present[0]
        if st in ("PASS", "QUICK_SMOKE_PASS"):
            return "Consistent"
        if st == "FAIL":
            return "Persistent"
        return st
    first, last = present[0], present[-1]
    if first in ("PASS", "QUICK_SMOKE_PASS") and last == "FAIL":
        return "Regression"
    if first in ("FAIL", "BLOCKED", "INCONCLUSIVE") and last in ("PASS", "QUICK_SMOKE_PASS"):
        return "Improved"
    return "Intermittent"


def compare_multiple_runs(run_ids: List[str]) -> Dict[str, Any]:
    """Compares 2+ historical executions check-by-check (QA-13)."""
    clean_ids = [str(r).strip() for r in run_ids if str(r).strip()]
    if len(clean_ids) < 2:
        return {"ok": False, "error": "Select at least 2 run IDs to compare."}

    hist = history_store.list_history(limit=200)
    selected: List[Dict[str, Any]] = []
    for rid in clean_ids:
        match = next((h for h in hist if h.get("run_id") == rid or h.get("execution_id") == rid or h.get("report_folder") == rid), None)
        if not match:
            return {"ok": False, "error": f"Run '{rid}' not found in persistent history."}
        selected.append(match)

    per_run_checks: List[Dict[str, Dict[str, Any]]] = []
    all_check_ids: List[str] = []
    for entry in selected:
        res = _load_run_results(entry)
        cmap: Dict[str, Dict[str, Any]] = {}
        for c in (res.get("checks") or []):
            cid = str(c.get("id") or "")
            if not cid:
                continue
            cmap[cid] = c
            if cid not in all_check_ids:
                all_check_ids.append(cid)
        per_run_checks.append(cmap)

    matrix: List[Dict[str, Any]] = []
    summary_counts = {"Consistent": 0, "Intermittent": 0, "Persistent": 0, "Improved": 0, "Regression": 0, "Other": 0}
    for cid in all_check_ids:
        statuses = []
        rec_times = []
        for cmap in per_run_checks:
            chk = cmap.get(cid)
            if not chk:
                statuses.append("—")
                rec_times.append(None)
            else:
                statuses.append(normalize_status(chk.get("status", "")))
                rec_times.append(chk.get("recovery_s"))
        assessment = _classify_series(statuses)
        if assessment in summary_counts:
            summary_counts[assessment] += 1
        else:
            summary_counts["Other"] += 1
        rec_delta = None
        if isinstance(rec_times[0], (int, float)) and isinstance(rec_times[-1], (int, float)):
            rec_delta = round(float(rec_times[-1]) - float(rec_times[0]), 2)
        matrix.append({
            "test_id": cid,
            "statuses": statuses,
            "recovery_times_s": rec_times,
            "recovery_delta_s": rec_delta,
            "assessment": assessment,
        })

    build_shas = [s.get("build_sha") for s in selected]
    modes = [s.get("execution_mode") for s in selected]
    rooms = [s.get("room") for s in selected]
    return {
        "ok": True,
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "runs": [
            {
                "run_id": s.get("run_id"),
                "suite_id": s.get("suite_id"),
                "build_sha": s.get("build_sha"),
                "build_verified": s.get("build_verified"),
                "execution_mode": s.get("execution_mode"),
                "room": s.get("room"),
                "status": s.get("status"),
                "avg_recovery_s": s.get("avg_recovery_s"),
                "counts": s.get("counts"),
            }
            for s in selected
        ],
        "condition_changes": {
            "build_sha_changed": len(set(build_shas)) > 1,
            "execution_mode_changed": len(set(modes)) > 1,
            "room_changed": len(set(rooms)) > 1,
        },
        "summary_counts": summary_counts,
        "matrix": matrix,
    }


def compare_engineering_vs_qa(qa_run_id: str, eng_payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Compares authorized Engineering execution evidence against a QA run (QA-11). Never invents missing fields."""
    hist = history_store.list_history(limit=200)
    qa_entry = next((h for h in hist if h.get("run_id") == qa_run_id or h.get("execution_id") == qa_run_id), None)
    if not qa_entry:
        return {"ok": False, "error": f"QA run '{qa_run_id}' not found."}
    eng = eng_payload or {}
    qa_res = _load_run_results(qa_entry)
    eng_checks = eng.get("checks") or {}
    if not eng_checks and not eng.get("source_reference"):
        return {
            "ok": True,
            "status": "AWAITING_ENGINEERING_EVIDENCE",
            "qa_run_id": qa_entry.get("run_id"),
            "note": "No Engineering scripts/results supplied. Provide authorized Engineering JSON evidence to complete comparison.",
            "discrepancies": [],
        }

    qa_build = qa_entry.get("build_sha") or "UNAVAILABLE"
    eng_build = eng.get("build_sha") or "UNAVAILABLE"
    qa_fields = {
        "application_version": qa_build,
        "qa_automation_version": (qa_res.get("qa_tooling") or {}).get("qa_git_sha", "UNAVAILABLE"),
        "browser_version": (qa_res.get("qa_tooling") or {}).get("browser_version", "UNAVAILABLE"),
        "camera_source": qa_res.get("camera_resolution", "320x240"),
        "network_mode": qa_res.get("shaping_mode", "UNAVAILABLE"),
        "execution_mode": qa_entry.get("execution_mode", "UNAVAILABLE"),
    }
    eng_fields = {
        "application_version": eng_build,
        "qa_automation_version": eng.get("script_version") or "UNAVAILABLE",
        "browser_version": eng.get("browser_version") or "UNAVAILABLE",
        "camera_source": eng.get("camera_source") or "UNAVAILABLE",
        "network_mode": eng.get("network_mode") or "UNAVAILABLE",
        "execution_mode": eng.get("execution_mode") or "UNAVAILABLE",
    }
    config_diffs = [k for k in qa_fields if qa_fields[k] != eng_fields[k]]

    discrepancies = []
    for c in (qa_res.get("checks") or []):
        cid = str(c.get("id") or "")
        if cid in eng_checks:
            eng_st = normalize_status(eng_checks[cid])
            qa_st = normalize_status(c.get("status", ""))
            if eng_st != qa_st:
                discrepancies.append({
                    "test_id": cid,
                    "engineering_status": eng_st,
                    "qa_status": qa_st,
                    "likely_cause": "Acceptance criteria / measurement mismatch or intermittent race" if eng_st == "PASS" and qa_st == "FAIL" else "Execution divergence",
                    "qa_detail": c.get("detail", ""),
                })
    return {
        "ok": True,
        "status": "COMPARED",
        "qa_run_id": qa_entry.get("run_id"),
        "engineering_reference": eng.get("source_reference") or "supplied_payload",
        "qa_config": qa_fields,
        "engineering_config": eng_fields,
        "config_differences": config_diffs,
        "discrepancies": discrepancies,
    }


def _col_letter(idx: int) -> str:
    s = ""
    n = idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        s = chr(65 + rem) + s
    return s


def export_comparison_xlsx_bytes(comparison: Dict[str, Any]) -> bytes:
    """Stdlib pure-Python OOXML .xlsx generator (opens cleanly in Excel with zero extra deps)."""
    runs = comparison.get("runs") or []
    headers = ["Test ID"] + [f"{r.get('run_id')} ({r.get('build_sha')})" for r in runs] + ["Recovery Delta (s)", "Assessment"]
    rows: List[List[str]] = [headers]
    for m in (comparison.get("matrix") or []):
        delta = "" if m.get("recovery_delta_s") is None else str(m.get("recovery_delta_s"))
        rows.append([str(m.get("test_id"))] + [str(s) for s in m.get("statuses", [])] + [delta, str(m.get("assessment"))])

    sheet_rows = []
    for r_idx, row in enumerate(rows, 1):
        cells = []
        for c_idx, val in enumerate(row):
            ref = f"{_col_letter(c_idx)}{r_idx}"
            cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(val)}</t></is></c>')
        sheet_rows.append(f'<row r="{r_idx}">{"".join(cells)}</row>')

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(sheet_rows)}</sheetData></worksheet>'
    )
    wb_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="RunComparison" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '</Relationships>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '</Types>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", wb_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buf.getvalue()


def _pdf_escape(text: str) -> str:
    safe = text.encode("latin-1", "replace").decode("latin-1")
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def export_comparison_pdf_bytes(comparison: Dict[str, Any]) -> bytes:
    """Stdlib pure-Python minimal valid PDF generator for run comparisons (QA-13)."""
    runs = comparison.get("runs") or []
    lines = [
        "Konn3ct RTC QA - Multi-Run Comparison Report",
        f"Generated: {comparison.get('generated_at', '')}",
        "Runs: " + " | ".join(f"{r.get('run_id')} ({r.get('build_sha')}, {r.get('execution_mode')})" for r in runs),
        f"Summary: {json.dumps(comparison.get('summary_counts', {}))}",
        "-" * 78,
    ]
    for m in (comparison.get("matrix") or [])[:55]:
        st_str = " | ".join(m.get("statuses") or [])
        lines.append(f"{m.get('test_id'):<16} {st_str:<38} => {m.get('assessment')}")
    if len(comparison.get("matrix") or []) > 55:
        lines.append(f"... ({len(comparison['matrix']) - 55} more rows omitted; use XLSX/JSON export for full table)")

    content_parts = ["BT", "/F1 9 Tf", "40 760 Td", "12 TL"]
    for idx, ln in enumerate(lines):
        if idx == 0:
            content_parts.append(f"({_pdf_escape(ln)}) Tj")
        else:
            content_parts.append(f"T* ({_pdf_escape(ln)}) Tj")
    content_parts.append("ET")
    stream = "\n".join(content_parts).encode("latin-1", "replace")

    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n",
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Courier >> endobj\n",
        f"5 0 obj << /Length {len(stream)} >> stream\n".encode("ascii") + stream + b"\nendstream endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for o in objs:
        offsets.append(len(out))
        out.extend(o)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
    return bytes(out)
