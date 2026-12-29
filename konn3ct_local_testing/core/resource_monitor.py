"""Stdlib-only host resource monitor and QA tooling version snapshot (QA-09, QA-12)."""

from __future__ import annotations

import datetime
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

BASE_DIR = Path(__file__).resolve().parent.parent


def _run_text(args: list[str], timeout_s: float = 4.0) -> str:
    try:
        res = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        return (res.stdout or "").strip()
    except Exception:
        return ""


def _sample_linux_cpu_pct(delay_s: float = 0.15) -> Optional[float]:
    stat_path = Path("/proc/stat")
    if not stat_path.exists():
        return None
    try:
        def _read_cpu():
            parts = stat_path.read_text(encoding="utf-8").splitlines()[0].split()
            vals = [int(v) for v in parts[1:]]
            idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
            total = sum(vals)
            return idle, total

        idle1, tot1 = _read_cpu()
        time.sleep(delay_s)
        idle2, tot2 = _read_cpu()
        d_tot = tot2 - tot1
        if d_tot <= 0:
            return 0.0
        d_idle = idle2 - idle1
        return round(max(0.0, min(100.0, (1.0 - (d_idle / d_tot)) * 100.0)), 1)
    except Exception:
        return None


def _read_linux_mem() -> Dict[str, Optional[float]]:
    mem_path = Path("/proc/meminfo")
    if not mem_path.exists():
        return {"mem_total_mb": None, "mem_available_mb": None, "mem_used_pct": None}
    try:
        info: Dict[str, int] = {}
        for line in mem_path.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                info[parts[0].rstrip(":")] = int(parts[1])  # kB
        total_kb = info.get("MemTotal", 0)
        avail_kb = info.get("MemAvailable", info.get("MemFree", 0))
        if total_kb <= 0:
            return {"mem_total_mb": None, "mem_available_mb": None, "mem_used_pct": None}
        used_pct = round(((total_kb - avail_kb) / total_kb) * 100.0, 1)
        return {
            "mem_total_mb": round(total_kb / 1024.0, 1),
            "mem_available_mb": round(avail_kb / 1024.0, 1),
            "mem_used_pct": used_pct,
        }
    except Exception:
        return {"mem_total_mb": None, "mem_available_mb": None, "mem_used_pct": None}


def _count_chromium_procs() -> Dict[str, Any]:
    if os.name == "posix" and shutil.which("ps"):
        out = _run_text(["ps", "-eo", "rss,comm,args"])
        count = 0
        rss_kb = 0
        for line in out.splitlines()[1:]:
            lower = line.lower()
            if "chrome" in lower or "chromium" in lower:
                parts = line.split(None, 2)
                if parts and parts[0].isdigit():
                    count += 1
                    rss_kb += int(parts[0])
        return {"chromium_proc_count": count, "chromium_rss_mb": round(rss_kb / 1024.0, 1)}
    return {"chromium_proc_count": None, "chromium_rss_mb": None}


def _count_posix_runtime() -> Dict[str, Optional[int]]:
    if os.name != "posix":
        return {"netns_count": 0, "xvfb_count": 0}
    netns_out = _run_text(["ip", "netns", "list"]) if shutil.which("ip") else ""
    netns_count = len([ln for ln in netns_out.splitlines() if ln.strip()])
    xvfb_out = _run_text(["pgrep", "-fc", "Xvfb"]) if shutil.which("pgrep") else ""
    xvfb_count = int(xvfb_out) if xvfb_out.isdigit() else 0
    return {"netns_count": netns_count, "xvfb_count": xvfb_count}


def _read_disk_usage() -> Dict[str, Optional[float]]:
    try:
        du = shutil.disk_usage(str(BASE_DIR))
        free_gb = round(du.free / (1024.0 ** 3), 2)
        total_gb = round(du.total / (1024.0 ** 3), 2)
        used_pct = round(((du.total - du.free) / du.total) * 100.0, 1) if du.total > 0 else 0.0
        return {"disk_total_gb": total_gb, "disk_free_gb": free_gb, "disk_used_pct": used_pct}
    except Exception:
        return {"disk_total_gb": None, "disk_free_gb": None, "disk_used_pct": None}


def _read_linux_net_dev() -> Dict[str, Any]:
    path = Path("/proc/net/dev")
    if not path.exists():
        return {"rx_bytes": None, "tx_bytes": None, "rx_errors": None, "tx_errors": None, "rx_drops": None, "tx_drops": None}
    try:
        rx_b = tx_b = rx_e = tx_e = rx_d = tx_d = 0
        for line in path.read_text(encoding="utf-8").splitlines()[2:]:
            if ":" not in line:
                continue
            iface, rest = line.split(":", 1)
            if iface.strip() == "lo":
                continue
            cols = rest.split()
            if len(cols) >= 12:
                rx_b += int(cols[0])
                rx_e += int(cols[2])
                rx_d += int(cols[3])
                tx_b += int(cols[8])
                tx_e += int(cols[10])
                tx_d += int(cols[11])
        return {"rx_bytes": rx_b, "tx_bytes": tx_b, "rx_errors": rx_e, "tx_errors": tx_e, "rx_drops": rx_d, "tx_drops": tx_d}
    except Exception:
        return {"rx_bytes": None, "tx_bytes": None, "rx_errors": None, "tx_errors": None, "rx_drops": None, "tx_drops": None}


def _read_cgroup_limits() -> Dict[str, Any]:
    """Read-only cgroup v2 check when running inside a container."""
    cg_mem = Path("/sys/fs/cgroup/memory.current")
    cg_cpu = Path("/sys/fs/cgroup/cpu.stat")
    out: Dict[str, Any] = {"cgroup_memory_mb": None, "cgroup_nr_throttled": None}
    try:
        if cg_mem.exists():
            raw = cg_mem.read_text(encoding="utf-8").strip()
            if raw.isdigit():
                out["cgroup_memory_mb"] = round(int(raw) / (1024.0 * 1024.0), 1)
        if cg_cpu.exists():
            for ln in cg_cpu.read_text(encoding="utf-8").splitlines():
                if ln.startswith("nr_throttled "):
                    val = ln.split()[1]
                    if val.isdigit():
                        out["cgroup_nr_throttled"] = int(val)
    except Exception:
        pass
    return out


DEFAULT_THRESHOLDS = {
    "cpu_max_pct": 95.0,
    "mem_min_avail_mb": 512.0,
    "disk_min_free_gb": 1.0,
    "load_max_per_cpu": 2.0,
}


def capture_host_resources(thresholds: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
    """Captures host CPU, memory, disk, network errors/drops, cgroup, Chromium, netns, and Xvfb snapshot (QA-09)."""
    th = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    cpu_cnt = os.cpu_count() or 1
    load_avg_1m: Optional[float] = None
    if os.name == "posix":
        try:
            load_avg_1m = round(os.getloadavg()[0], 2)
        except Exception:
            load_avg_1m = None

    cpu_util_pct = _sample_linux_cpu_pct() if os.name == "posix" else None
    mem = _read_linux_mem()
    disk = _read_disk_usage()
    net = _read_linux_net_dev()
    cg = _read_cgroup_limits()
    chrom = _count_chromium_procs()
    rt = _count_posix_runtime()

    mem_avail = mem["mem_available_mb"]
    infra_healthy = True
    health_notes = []
    if mem_avail is not None and mem_avail < th["mem_min_avail_mb"]:
        infra_healthy = False
        health_notes.append(f"Low available RAM ({mem_avail} MB < {th['mem_min_avail_mb']} MB)")
    if cpu_util_pct is not None and cpu_util_pct > th["cpu_max_pct"]:
        infra_healthy = False
        health_notes.append(f"CPU saturated ({cpu_util_pct}% > {th['cpu_max_pct']}%)")
    if disk["disk_free_gb"] is not None and disk["disk_free_gb"] < th["disk_min_free_gb"]:
        infra_healthy = False
        health_notes.append(f"Low free disk ({disk['disk_free_gb']} GB < {th['disk_min_free_gb']} GB)")
    if load_avg_1m is not None and load_avg_1m > (cpu_cnt * th["load_max_per_cpu"]):
        infra_healthy = False
        health_notes.append(f"High load average ({load_avg_1m} > {cpu_cnt * th['load_max_per_cpu']:.1f})")

    return {
        "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
        "cpu_count": cpu_cnt,
        "load_avg_1m": load_avg_1m,
        "cpu_util_pct": cpu_util_pct,
        "mem_total_mb": mem["mem_total_mb"],
        "mem_available_mb": mem_avail,
        "mem_used_pct": mem["mem_used_pct"],
        **disk,
        "net_rx_errors": net["rx_errors"],
        "net_tx_errors": net["tx_errors"],
        "net_rx_drops": net["rx_drops"],
        "net_tx_drops": net["tx_drops"],
        **cg,
        "chromium_proc_count": chrom["chromium_proc_count"],
        "chromium_rss_mb": chrom["chromium_rss_mb"],
        "netns_count": rt["netns_count"],
        "xvfb_count": rt["xvfb_count"],
        "thresholds": th,
        "infra_healthy": infra_healthy,
        "health_notes": health_notes,
    }


def capture_qa_tooling_snapshot(
    browser_version: Optional[str] = None,
    camera_fixture_version: str = "y4m-rgb-bar-v2 (320x240@15 default)",
    network_profile_version: str = "ANP-v1.2",
    test_specification_version: str = "RTC-001..100 v1.2",
) -> Dict[str, Any]:
    """Full QA-12 tooling traceability snapshot."""
    base = get_qa_repo_version(browser_version=browser_version)
    return {
        **base,
        "qa_automation_commit_sha": base["qa_git_sha"],
        "test_specification_version": test_specification_version,
        "operating_system": platform.system(),
        "kernel_version": platform.release(),
        "network_profile_version": network_profile_version,
        "camera_fixture_version": camera_fixture_version,
    }


def get_qa_repo_version(browser_version: Optional[str] = None) -> Dict[str, Any]:
    """Captures exact QA automation repository commit, Python, Playwright, and Chromium versions."""
    qa_sha = _run_text(["git", "-C", str(BASE_DIR), "rev-parse", "--short", "HEAD"]) or "unknown"
    qa_branch = _run_text(["git", "-C", str(BASE_DIR), "rev-parse", "--abbrev-ref", "HEAD"]) or "unknown"
    dirty_out = _run_text(["git", "-C", str(BASE_DIR), "status", "--porcelain", "--", "."])
    qa_dirty = bool(dirty_out.strip())

    pw_ver = "unknown"
    try:
        from importlib.metadata import version as pkg_version

        pw_ver = pkg_version("playwright")
    except Exception:
        pass

    return {
        "qa_git_sha": qa_sha,
        "qa_git_branch": qa_branch,
        "qa_git_dirty": qa_dirty,
        "python_version": sys.version.split()[0],
        "playwright_version": pw_ver,
        "browser_version": browser_version or "unknown",
        "platform": platform.platform(),
    }
