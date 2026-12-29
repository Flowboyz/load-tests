"""True WebRTC UDP/TCP network shaper using isolated Linux ip netns + tc netem, with CDP fallback."""

from __future__ import annotations

import asyncio
import atexit
import copy
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import aiohttp

_SHAPERS_LOCK = threading.Lock()
_ACTIVE_SHAPERS: List["NetemShaper"] = []


def _cleanup_all_shapers() -> None:
    with _SHAPERS_LOCK:
        shapers = list(_ACTIVE_SHAPERS)
    for sh in shapers:
        try:
            sh.cleanup()
        except Exception:
            pass


atexit.register(_cleanup_all_shapers)


def _install_signal_cleanup_hooks() -> None:
    """Installs SIGTERM/SIGINT cleanup on main thread so crashed/killed runs release netns."""
    if threading.current_thread() is not threading.main_thread():
        return
    for sig_name in ("SIGTERM", "SIGINT"):
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        prev = signal.getsignal(sig)
        if callable(prev):
            continue

        def _handler(signum, frame, _prev=prev):
            _cleanup_all_shapers()
            raise KeyboardInterrupt(f"Signal {signum} received; cleaned up NetEm shapers.")

        try:
            signal.signal(sig, _handler)
        except Exception:
            pass


_install_signal_cleanup_hooks()


def _cmd(args: List[str], check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, check=check)


def is_linux_netem_available() -> bool:
    """Returns True when running on Linux as root with ip and tc installed."""
    if os.name != "posix":
        return False
    try:
        if os.geteuid() != 0:
            return False
    except AttributeError:
        return False
    return bool(shutil.which("ip") and shutil.which("tc") and shutil.which("iptables"))


def _pick_free_port(bind_ip: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("0.0.0.0", 0))
        return int(s.getsockname()[1])


def _default_uplink_iface() -> str:
    res = _cmd(["ip", "route", "show", "default"], check=False)
    for line in res.stdout.splitlines():
        parts = line.split()
        if "dev" in parts:
            idx = parts.index("dev")
            if idx + 1 < len(parts):
                return parts[idx + 1]
    return "eth0"


def _pick_free_subnet_octet() -> int:
    """Picks an unused /24 octet in 10.201.<oct>.0/24 across live interfaces and class state."""
    used = set()
    if os.name == "posix" and shutil.which("ip"):
        res = _cmd(["ip", "-o", "addr", "show"], check=False)
        for m in re.finditer(r"10\.201\.(\d{1,3})\.", res.stdout or ""):
            used.add(int(m.group(1)))
    with _SHAPERS_LOCK:
        for sh in _ACTIVE_SHAPERS:
            parts = sh.subnet_cidr.split(".")
            if len(parts) >= 3 and parts[2].isdigit():
                used.add(int(parts[2]))
        for _ in range(230):
            cand = NetemShaper._next_octet
            NetemShaper._next_octet = 10 + ((NetemShaper._next_octet - 9) % 230)
            if cand not in used:
                return cand
    return 10


class NetemShaper:
    """Isolates a Playwright browser in a Linux network namespace for real WebRTC UDP shaping."""

    # Class-level counter to allocate unique /24 subnets (10.201.<oct>.0/24)
    _next_octet = 10

    def __init__(self, enabled: bool = True) -> None:
        self.requested_netem = enabled
        self.use_netem = enabled and is_linux_netem_available()
        self.mode = "linux_netem" if self.use_netem else "cdp_fallback"

        self.uid = uuid.uuid4().hex[:6]
        self.ns_name = f"qa_ns_{self.uid}"
        self.veth_host = f"vh_{self.uid}"
        self.veth_ns = f"vn_{self.uid}"

        self.subnet_cidr = f"10.201.10.0/24"
        oct_val = _pick_free_subnet_octet()
        self.subnet_cidr = f"10.201.{oct_val}.0/24"
        self.host_ip = f"10.201.{oct_val}.1"
        self.ns_ip = f"10.201.{oct_val}.2"
        self.wan_iface = ""

        self._netns_dir = Path(f"/etc/netns/{self.ns_name}")
        self._browser_proc: Optional[subprocess.Popen] = None
        self._proxy_proc: Optional[subprocess.Popen] = None
        self._cdp_session = None
        self._setup_done = False
        self.last_applied_profile: Optional[Dict[str, Any]] = None
        self.impairment_started_at: Optional[str] = None
        self.impairment_ended_at: Optional[str] = None
        self.last_blackout_actual_s: Optional[float] = None
        self.restoration_evidence: Optional[Dict[str, Any]] = None
        with _SHAPERS_LOCK:
            _ACTIVE_SHAPERS.append(self)

    def setup_namespace(self) -> None:
        """Creates isolated network namespace, veth pair, NAT, and PRIO/netem qdiscs."""
        if not self.use_netem or self._setup_done:
            return

        self.wan_iface = _default_uplink_iface()

        # Enable IPv4 forwarding safely
        _cmd(["sysctl", "-w", "net.ipv4.ip_forward=1"], check=False)

        # Create netns + DNS
        _cmd(["ip", "netns", "add", self.ns_name])
        self._netns_dir.mkdir(parents=True, exist_ok=True)
        (self._netns_dir / "resolv.conf").write_text("nameserver 8.8.8.8\nnameserver 1.1.1.1\n", encoding="utf-8")

        # Create veth pair and assign IPs
        _cmd(["ip", "link", "add", self.veth_host, "type", "veth", "peer", "name", self.veth_ns])
        _cmd(["ip", "link", "set", self.veth_ns, "netns", self.ns_name])

        _cmd(["ip", "addr", "add", f"{self.host_ip}/24", "dev", self.veth_host])
        _cmd(["ip", "link", "set", self.veth_host, "up"])

        _cmd(["ip", "netns", "exec", self.ns_name, "ip", "link", "set", "lo", "up"])
        _cmd(["ip", "netns", "exec", self.ns_name, "ip", "addr", "add", f"{self.ns_ip}/24", "dev", self.veth_ns])
        _cmd(["ip", "netns", "exec", self.ns_name, "ip", "link", "set", self.veth_ns, "up"])
        _cmd(["ip", "netns", "exec", self.ns_name, "ip", "route", "add", "default", "via", self.host_ip])

        # Scoped NAT + FORWARD rules ONLY for this namespace's subnet
        _cmd(["iptables", "-t", "nat", "-A", "POSTROUTING", "-s", self.subnet_cidr, "-o", self.wan_iface, "-j", "MASQUERADE"])
        _cmd(["iptables", "-I", "FORWARD", "1", "-i", self.veth_host, "-o", self.wan_iface, "-j", "ACCEPT"])
        _cmd(["iptables", "-I", "FORWARD", "1", "-i", self.wan_iface, "-o", self.veth_host, "-m", "state", "--state", "RELATED,ESTABLISHED", "-j", "ACCEPT"])

        # Install 2-band prio qdiscs so CDP traffic (to/from host_ip) bypasses shaping (band 1)
        # while all external TCP + WebRTC UDP traffic uses band 2 (1:2 -> handle 20:)
        # Host side (downlink to browser)
        _cmd(["tc", "qdisc", "add", "dev", self.veth_host, "root", "handle", "1:", "prio", "bands", "3", "priomap", "1", "1", "1", "1", "1", "1", "1", "1", "1", "1", "1", "1", "1", "1", "1", "1"])
        _cmd(["tc", "qdisc", "add", "dev", self.veth_host, "parent", "1:1", "handle", "10:", "pfifo"])
        _cmd(["tc", "qdisc", "add", "dev", self.veth_host, "parent", "1:2", "handle", "20:", "netem", "delay", "0ms"])
        _cmd(["tc", "filter", "add", "dev", self.veth_host, "protocol", "ip", "parent", "1:0", "prio", "1", "u32", "match", "ip", "src", f"{self.host_ip}/32", "flowid", "1:1"])

        # Namespace side (uplink from browser)
        _cmd(["ip", "netns", "exec", self.ns_name, "tc", "qdisc", "add", "dev", self.veth_ns, "root", "handle", "1:", "prio", "bands", "3", "priomap", "1", "1", "1", "1", "1", "1", "1", "1", "1", "1", "1", "1", "1", "1", "1", "1"])
        _cmd(["ip", "netns", "exec", self.ns_name, "tc", "qdisc", "add", "dev", self.veth_ns, "parent", "1:1", "handle", "10:", "pfifo"])
        _cmd(["ip", "netns", "exec", self.ns_name, "tc", "qdisc", "add", "dev", self.veth_ns, "parent", "1:2", "handle", "20:", "netem", "delay", "0ms"])
        _cmd(["ip", "netns", "exec", self.ns_name, "tc", "filter", "add", "dev", self.veth_ns, "protocol", "ip", "parent", "1:0", "prio", "1", "u32", "match", "ip", "dst", f"{self.host_ip}/32", "flowid", "1:1"])

        self._setup_done = True

    async def launch_browser_in_netns(
        self,
        playwright_obj,
        launch_args: List[str],
        headed: bool = False,
        display: Optional[str] = None,
    ):
        """Launches Chromium inside the isolated Linux netns and connects Playwright via CDP."""
        self.setup_namespace()
        cdp_port = _pick_free_port(self.ns_ip)

        exe_path = playwright_obj.chromium.executable_path
        if not exe_path or not os.path.exists(exe_path):
            for cand in ("google-chrome", "chromium", "chromium-browser"):
                found = shutil.which(cand)
                if found:
                    exe_path = found
                    break
        if not exe_path:
            raise RuntimeError("No Chromium/Chrome executable found for NetemShaper")

        user_data_dir = f"/tmp/qa_chrome_{self.uid}"
        os.makedirs(user_data_dir, exist_ok=True)

        chrome_cmd = [
            "ip",
            "netns",
            "exec",
            self.ns_name,
            exe_path,
            f"--remote-debugging-port={cdp_port}",
            "--remote-allow-origins=*",
            f"--user-data-dir={user_data_dir}",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        if not headed:
            chrome_cmd.append("--headless=new")
        elif not any(a.startswith("--window-size=") for a in launch_args):
            chrome_cmd.append("--window-size=1280,800")
        chrome_cmd.extend(launch_args)
        chrome_cmd.append("about:blank")

        # Forward ns_ip:cdp_port -> 127.0.0.1:cdp_port inside netns because Chrome 160 binds CDP to 127.0.0.1 only
        relay_code = (
            "import asyncio, sys\n"
            "ns_ip, port = sys.argv[1], int(sys.argv[2])\n"
            "async def pipe(r, w):\n"
            "    try:\n"
            "        while d := await r.read(65536):\n"
            "            w.write(d); await w.drain()\n"
            "    except Exception:\n"
            "        pass\n"
            "    finally:\n"
            "        w.close()\n"
            "async def handle(cr, cw):\n"
            "    try:\n"
            "        sr, sw = await asyncio.open_connection('127.0.0.1', port)\n"
            "        await asyncio.gather(pipe(cr, sw), pipe(sr, cw))\n"
            "    except Exception:\n"
            "        cw.close()\n"
            "async def main():\n"
            "    srv = await asyncio.start_server(handle, ns_ip, port)\n"
            "    async with srv: await srv.serve_forever()\n"
            "asyncio.run(main())\n"
        )
        self._proxy_proc = subprocess.Popen(
            ["ip", "netns", "exec", self.ns_name, sys.executable, "-c", relay_code, self.ns_ip, str(cdp_port)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        proc_env = {**os.environ, "DISPLAY": display} if display else None
        self._browser_proc = subprocess.Popen(
            chrome_cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=proc_env,
        )

        # Wait until CDP HTTP endpoint inside netns is listening and resolve websocket URL
        cdp_url = f"http://{self.ns_ip}:{cdp_port}"
        ws_url = None
        deadline = time.time() + 15.0
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=1.5)) as sess:
            while time.time() < deadline:
                if self._browser_proc.poll() is not None:
                    raise RuntimeError(f"Chromium inside netns {self.ns_name} exited prematurely ({self._browser_proc.returncode})")
                try:
                    async with sess.get(f"{cdp_url}/json/version") as resp:
                        if resp.status == 200:
                            info = await resp.json()
                            raw_ws = info.get("webSocketDebuggerUrl") or ""
                            if raw_ws:
                                ws_url = raw_ws.replace("127.0.0.1", self.ns_ip)
                                break
                except Exception:
                    pass
                await asyncio.sleep(0.2)
            else:
                raise RuntimeError(f"Timed out waiting for Chromium CDP endpoint at {cdp_url}")

        browser = await playwright_obj.chromium.connect_over_cdp(ws_url or cdp_url)
        return browser

    def attach_cdp_fallback(self, cdp_session) -> None:
        self._cdp_session = cdp_session

    async def apply_profile(self, profile: Dict[str, Any]) -> Dict[str, Any]:
        """Applies ANP/asymmetric bandwidth, RTT delay, jitter, and packet loss independently per direction."""
        direction = str(profile.get("direction") or "both").strip().lower()
        base_down_kbps = int(profile.get("down_kbps", 25000))
        base_up_kbps = int(profile.get("up_kbps", 10000))
        base_rtt_ms = float(profile.get("rtt_ms", 20))
        base_jitter_ms = float(profile.get("jitter_ms", 3))
        base_loss_pct = float(profile.get("loss_pct", 0.0))

        down_delay = float(profile.get("down_rtt_ms", base_rtt_ms / 2.0))
        up_delay = float(profile.get("up_rtt_ms", base_rtt_ms / 2.0))
        down_jitter = float(profile.get("down_jitter_ms", base_jitter_ms / 2.0))
        up_jitter = float(profile.get("up_jitter_ms", base_jitter_ms / 2.0))
        down_loss = float(profile.get("down_loss_pct", base_loss_pct))
        up_loss = float(profile.get("up_loss_pct", base_loss_pct))
        down_kbps = base_down_kbps
        up_kbps = base_up_kbps

        if direction == "uplink":
            down_kbps, down_delay, down_jitter, down_loss = 25000, 0.0, 0.0, 0.0
        elif direction == "downlink":
            up_kbps, up_delay, up_jitter, up_loss = 10000, 0.0, 0.0, 0.0

        applied_info = {
            "mode": "linux_netem" if self.use_netem else "cdp_fallback",
            "direction": direction,
            "down_kbps": down_kbps,
            "up_kbps": up_kbps,
            "down_delay_ms": round(down_delay, 1),
            "up_delay_ms": round(up_delay, 1),
            "rtt_ms": round(down_delay + up_delay, 1),
            "down_jitter_ms": round(down_jitter, 1),
            "up_jitter_ms": round(up_jitter, 1),
            "jitter_ms": round(down_jitter + up_jitter, 1),
            "down_loss_pct": round(down_loss, 2),
            "up_loss_pct": round(up_loss, 2),
            "loss_pct": round(max(down_loss, up_loss), 2),
        }

        if self.use_netem:
            down_limit = 150 if down_kbps < 500 else 500
            up_limit = 150 if up_kbps < 500 else 500

            # Delete existing handle 20: first so any stale rate, loss, or buffered queue is completely flushed
            _cmd(["tc", "qdisc", "del", "dev", self.veth_host, "parent", "1:2", "handle", "20:"], check=False)
            _cmd(["ip", "netns", "exec", self.ns_name, "tc", "qdisc", "del", "dev", self.veth_ns, "parent", "1:2", "handle", "20:"], check=False)

            down_cmd = [
                "tc", "qdisc", "add", "dev", self.veth_host, "parent", "1:2", "handle", "20:", "netem",
                "limit", str(down_limit),
                "delay", f"{max(0.0, down_delay):.1f}ms", f"{max(0.0, down_jitter):.1f}ms", "rate", f"{down_kbps}kbit",
            ]
            up_cmd = [
                "ip", "netns", "exec", self.ns_name,
                "tc", "qdisc", "add", "dev", self.veth_ns, "parent", "1:2", "handle", "20:", "netem",
                "limit", str(up_limit),
                "delay", f"{max(0.0, up_delay):.1f}ms", f"{max(0.0, up_jitter):.1f}ms", "rate", f"{up_kbps}kbit",
            ]
            if down_loss > 0:
                down_cmd.extend(["loss", f"{down_loss:.2f}%"])
            if up_loss > 0:
                up_cmd.extend(["loss", f"{up_loss:.2f}%"])

            _cmd(down_cmd)
            _cmd(up_cmd)
            self.impairment_started_at = datetime.datetime.now().isoformat(timespec="seconds")
            applied_info["impairment_started_at"] = self.impairment_started_at
            applied_info["namespace"] = self.ns_name
            applied_info["veth_host"] = self.veth_host
            applied_info["veth_ns"] = self.veth_ns
            applied_info["down_limit"] = down_limit
            applied_info["up_limit"] = up_limit
            applied_info["requested_profile"] = copy.deepcopy(profile)
            self.last_applied_profile = applied_info
            return applied_info

        if self._cdp_session is not None:
            await self._cdp_session.send("Network.enable")
            await self._cdp_session.send(
                "Network.emulateNetworkConditions",
                {
                    "offline": False,
                    "latency": applied_info["rtt_ms"],
                    "downloadThroughput": int(down_kbps * 1000 / 8),
                    "uploadThroughput": int(up_kbps * 1000 / 8),
                },
            )
        self.last_applied_profile = applied_info
        return applied_info

    def get_tc_qdisc_snapshot(self) -> Dict[str, str]:
        """Captures live tc qdisc state on both host (downlink) and netns (uplink) veth interfaces."""
        if not (self.use_netem and self._setup_done):
            return {}
        host_out = _cmd(["tc", "qdisc", "show", "dev", self.veth_host], check=False).stdout.strip()
        ns_out = _cmd(
            ["ip", "netns", "exec", self.ns_name, "tc", "qdisc", "show", "dev", self.veth_ns],
            check=False,
        ).stdout.strip()
        return {"downlink_host_tc": host_out, "uplink_ns_tc": ns_out}

    async def measure_link_probe(
        self,
        target_host: str = "1.1.1.1",
        count: int = 20,
        interval_s: float = 0.15,
    ) -> Dict[str, Any]:
        """Runs attributable ICMP probe inside netns + tc qdisc snapshot to verify shaping took effect."""
        if not (self.use_netem and self._setup_done):
            return {
                "probe_mode": "unavailable_cdp_fallback",
                "verified_effective": False,
                "sample_count": 0,
                "tc_snapshot": {},
                "note": "ICMP probe unavailable in CDP fallback mode; Linux netns/tc required for UDP/ICMP verification.",
            }

        pings = max(4, int(count))
        iv = max(0.1, float(interval_s))

        def _run_ping() -> subprocess.CompletedProcess:
            return _cmd(
                [
                    "ip", "netns", "exec", self.ns_name,
                    "ping", "-c", str(pings), "-i", f"{iv:.2f}", "-W", "2", target_host,
                ],
                check=False,
            )

        res = await asyncio.to_thread(_run_ping)
        out = res.stdout or ""
        m_loss = re.search(r"(\d+(?:\.\d+)?)%\s+packet loss", out)
        m_rtt = re.search(r"=\s*[\d.]+/([\d.]+)/([\d.]+)/([\d.]+)\s*ms", out)
        loss_measured = float(m_loss.group(1)) if m_loss else None
        avg_rtt_measured = float(m_rtt.group(1)) if m_rtt else None
        max_rtt_measured = float(m_rtt.group(2)) if m_rtt else None
        jitter_mdev_measured = float(m_rtt.group(3)) if m_rtt else None

        tc_snap = self.get_tc_qdisc_snapshot()
        prof = self.last_applied_profile or {}
        expected_rtt = float(prof.get("rtt_ms") or 0.0)
        expected_loss = float(prof.get("loss_pct") or 0.0)
        expected_down_kbps = int(prof.get("down_kbps") or 0)
        expected_up_kbps = int(prof.get("up_kbps") or 0)

        down_tc = tc_snap.get("downlink_host_tc", "")
        up_tc = tc_snap.get("uplink_ns_tc", "")
        combined_tc = f"{down_tc}\n{up_tc}"

        tc_has_loss = ("loss " in combined_tc) if expected_loss > 0 else True
        tc_has_rate = True
        if 0 < expected_down_kbps < 25000 and "rate " not in down_tc:
            tc_has_rate = False
        if 0 < expected_up_kbps < 10000 and "rate " not in up_tc:
            tc_has_rate = False

        rtt_ok = (avg_rtt_measured is not None) and (expected_rtt < 60.0 or avg_rtt_measured >= expected_rtt * 0.5)
        verified = bool(rtt_ok and tc_has_loss and tc_has_rate)

        return {
            "probe_mode": "linux_netns_icmp",
            "target": target_host,
            "sample_count": pings,
            "avg_rtt_ms": avg_rtt_measured,
            "max_rtt_ms": max_rtt_measured,
            "jitter_mdev_ms": jitter_mdev_measured,
            "loss_pct": loss_measured,
            "expected_rtt_ms": expected_rtt,
            "expected_loss_pct": expected_loss,
            "tc_has_loss": tc_has_loss,
            "tc_has_rate": tc_has_rate,
            "tc_snapshot": tc_snap,
            "namespace": self.ns_name,
            "impairment_started_at": self.impairment_started_at,
            "verified_effective": verified,
            "low_loss_precision_note": (
                "20 ICMP probes verify connectivity and RTT reliably; low-percentage loss (<5%) carries statistical variance — correlate with WebRTC inbound-rtp stats."
            ),
        }

    @staticmethod
    def compare_with_media_path(probe: Optional[Dict[str, Any]], webrtc_stats: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """Correlates NetEm/ICMP probe measurements against WebRTC media-path RTT/jitter/loss (QA-08)."""
        p = probe or {}
        w = webrtc_stats or {}
        icmp_rtt = p.get("avg_rtt_ms")
        media_rtt = w.get("media_rtt_ms")
        delta = None
        if isinstance(icmp_rtt, (int, float)) and isinstance(media_rtt, (int, float)):
            delta = round(float(media_rtt) - float(icmp_rtt), 1)
        return {
            "icmp_avg_rtt_ms": icmp_rtt,
            "icmp_loss_pct": p.get("loss_pct"),
            "webrtc_media_rtt_ms": media_rtt,
            "webrtc_jitter_ms": w.get("inbound_video_jitter_ms"),
            "webrtc_video_lost_delta": w.get("inbound_video_lost_delta"),
            "rtt_delta_ms": delta,
            "correlated": delta is not None and abs(delta) <= max(80.0, float(icmp_rtt or 0) * 0.8),
        }

    async def verify_clean_link(
        self,
        target_host: str = "1.1.1.1",
        count: int = 6,
    ) -> Dict[str, Any]:
        """Verifies NO residual netem rate/loss limits remain and ICMP path is healthy before a test."""
        if not (self.use_netem and self._setup_done):
            return {
                "clean": True,
                "probe_mode": "cdp_fallback",
                "tc_clean": True,
                "avg_rtt_ms": None,
                "loss_pct": None,
                "tc_snapshot": {},
                "reason": "CDP fallback mode (no Linux tc qdisc attached).",
            }

        tc_snap = self.get_tc_qdisc_snapshot()
        combined_tc = f"{tc_snap.get('downlink_host_tc', '')}\n{tc_snap.get('uplink_ns_tc', '')}"
        has_stale_loss = "loss " in combined_tc
        has_stale_rate = "rate " in combined_tc
        tc_clean = (not has_stale_loss) and (not has_stale_rate)

        def _run_ping() -> subprocess.CompletedProcess:
            return _cmd(
                ["ip", "netns", "exec", self.ns_name, "ping", "-c", str(max(3, count)), "-i", "0.2", "-W", "2", target_host],
                check=False,
            )

        res = await asyncio.to_thread(_run_ping)
        out = res.stdout or ""
        m_loss = re.search(r"(\d+(?:\.\d+)?)%\s+packet loss", out)
        m_rtt = re.search(r"=\s*[\d.]+/([\d.]+)/([\d.]+)/([\d.]+)\s*ms", out)
        loss_measured = float(m_loss.group(1)) if m_loss else None
        avg_rtt_measured = float(m_rtt.group(1)) if m_rtt else None

        icmp_clean = (loss_measured == 0.0) and (avg_rtt_measured is not None) and (avg_rtt_measured < 150.0)
        clean = tc_clean and icmp_clean
        reasons = []
        if has_stale_loss:
            reasons.append("stale tc loss rule detected")
        if has_stale_rate:
            reasons.append("stale tc rate limit detected")
        if not icmp_clean:
            reasons.append(f"ICMP probe unhealthy (avg_rtt={avg_rtt_measured}ms, loss={loss_measured}%)")
        return {
            "clean": clean,
            "probe_mode": "linux_netns_icmp",
            "tc_clean": tc_clean,
            "avg_rtt_ms": avg_rtt_measured,
            "loss_pct": loss_measured,
            "tc_snapshot": tc_snap,
            "reason": "; ".join(reasons) if reasons else "clean link verified",
        }

    async def apply_fluctuations(
        self,
        prof_a: Dict[str, Any],
        prof_b: Dict[str, Any],
        cycles: int = 4,
        step_s: float = 2.5,
    ) -> None:
        """Alternates rapidly between two profiles to test banner stability & hysteresis."""
        for _ in range(max(1, cycles)):
            await self.apply_profile(prof_a)
            await asyncio.sleep(step_s)
            await self.apply_profile(prof_b)
            await asyncio.sleep(step_s)

    async def apply_gradual_ramp(self, profiles_seq: List[Dict[str, Any]], step_s: float = 3.0) -> None:
        """Steps gradually through a sequence of profiles (ramp down or ramp up)."""
        for p in profiles_seq:
            await self.apply_profile(p)
            await asyncio.sleep(step_s)

    async def clear_shaping(self, verify: bool = False) -> Optional[Dict[str, Any]]:
        """Restores full unshaped network conditions (and optionally verifies clean link)."""
        self.impairment_ended_at = datetime.datetime.now().isoformat(timespec="seconds")
        self.last_applied_profile = None
        if self.use_netem and self._setup_done:
            _cmd(["tc", "qdisc", "del", "dev", self.veth_host, "parent", "1:2", "handle", "20:"], check=False)
            _cmd(["tc", "qdisc", "add", "dev", self.veth_host, "parent", "1:2", "handle", "20:", "netem", "delay", "0ms"], check=True)
            _cmd(["ip", "netns", "exec", self.ns_name, "tc", "qdisc", "del", "dev", self.veth_ns, "parent", "1:2", "handle", "20:"], check=False)
            _cmd(["ip", "netns", "exec", self.ns_name, "tc", "qdisc", "add", "dev", self.veth_ns, "parent", "1:2", "handle", "20:", "netem", "delay", "0ms"], check=True)
            if verify:
                ev = await self.verify_clean_link()
                ev["restored_at"] = self.impairment_ended_at
                self.restoration_evidence = ev
                return ev
            return None

        if self._cdp_session is not None:
            await self._cdp_session.send(
                "Network.emulateNetworkConditions",
                {"offline": False, "latency": 10, "downloadThroughput": -1, "uploadThroughput": -1},
            )
        if verify:
            ev = {"clean": True, "probe_mode": "cdp_fallback", "tc_clean": True, "reason": "CDP reset", "restored_at": self.impairment_ended_at}
            self.restoration_evidence = ev
            return ev
        return None

    async def blackout(self, duration_s: float) -> str:
        """Drops 100% of WebRTC UDP + signaling TCP traffic (keeping CDP alive) for duration_s."""
        t0 = time.monotonic()
        self.impairment_started_at = datetime.datetime.now().isoformat(timespec="seconds")
        if self.use_netem and self._setup_done:
            rules_add = [
                ["ip", "netns", "exec", self.ns_name, "iptables", "-I", "INPUT", "1", "!", "-s", self.host_ip, "-j", "DROP"],
                ["ip", "netns", "exec", self.ns_name, "iptables", "-I", "OUTPUT", "1", "!", "-d", self.host_ip, "-j", "DROP"],
            ]
            rules_del = [
                ["ip", "netns", "exec", self.ns_name, "iptables", "-D", "INPUT", "!", "-s", self.host_ip, "-j", "DROP"],
                ["ip", "netns", "exec", self.ns_name, "iptables", "-D", "OUTPUT", "!", "-d", self.host_ip, "-j", "DROP"],
            ]
            for r in rules_add:
                _cmd(r)
            try:
                await asyncio.sleep(duration_s)
            finally:
                for r in rules_del:
                    _cmd(r, check=False)
                self.impairment_ended_at = datetime.datetime.now().isoformat(timespec="seconds")
                self.last_blackout_actual_s = round(time.monotonic() - t0, 2)
            return "linux_netem"

        if self._cdp_session is not None:
            await self._cdp_session.send("Network.enable")
            await self._cdp_session.send(
                "Network.emulateNetworkConditions",
                {"offline": True, "latency": 0, "downloadThroughput": 0, "uploadThroughput": 0},
            )
            try:
                await asyncio.sleep(duration_s)
            finally:
                await self._cdp_session.send(
                    "Network.emulateNetworkConditions",
                    {"offline": False, "latency": 20, "downloadThroughput": -1, "uploadThroughput": -1},
                )
                self.impairment_ended_at = datetime.datetime.now().isoformat(timespec="seconds")
                self.last_blackout_actual_s = round(time.monotonic() - t0, 2)
        else:
            await asyncio.sleep(duration_s)
            self.impairment_ended_at = datetime.datetime.now().isoformat(timespec="seconds")
            self.last_blackout_actual_s = round(time.monotonic() - t0, 2)
        return "cdp_fallback"

    def cleanup(self) -> None:
        for proc_attr in ("_browser_proc", "_proxy_proc"):
            proc = getattr(self, proc_attr, None)
            if proc is not None:
                try:
                    proc.terminate()
                    proc.wait(timeout=3)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                setattr(self, proc_attr, None)

        if self.use_netem and self._setup_done:
            if self.wan_iface:
                _cmd(["iptables", "-t", "nat", "-D", "POSTROUTING", "-s", self.subnet_cidr, "-o", self.wan_iface, "-j", "MASQUERADE"], check=False)
                _cmd(["iptables", "-D", "FORWARD", "-i", self.veth_host, "-o", self.wan_iface, "-j", "ACCEPT"], check=False)
                _cmd(["iptables", "-D", "FORWARD", "-i", self.wan_iface, "-o", self.veth_host, "-m", "state", "--state", "RELATED,ESTABLISHED", "-j", "ACCEPT"], check=False)
            _cmd(["ip", "link", "del", self.veth_host], check=False)
            _cmd(["ip", "netns", "del", self.ns_name], check=False)
            try:
                shutil.rmtree(self._netns_dir, ignore_errors=True)
                shutil.rmtree(f"/tmp/qa_chrome_{self.uid}", ignore_errors=True)
            except Exception:
                pass
            self._setup_done = False
        with _SHAPERS_LOCK:
            if self in _ACTIVE_SHAPERS:
                _ACTIVE_SHAPERS.remove(self)


def get_default_anp_copy() -> Dict[str, Dict[str, Any]]:
    return copy.deepcopy(
        {
            "ANP-01": {"name": "Strong", "down_kbps": 25000, "up_kbps": 10000, "rtt_ms": 20, "jitter_ms": 3, "loss_pct": 0.0},
            "ANP-02": {"name": "Good", "down_kbps": 5000, "up_kbps": 2500, "rtt_ms": 60, "jitter_ms": 10, "loss_pct": 0.5},
            "ANP-03": {"name": "Constrained", "down_kbps": 1000, "up_kbps": 600, "rtt_ms": 160, "jitter_ms": 30, "loss_pct": 3.0},
            "ANP-04": {"name": "Poor", "down_kbps": 350, "up_kbps": 220, "rtt_ms": 340, "jitter_ms": 70, "loss_pct": 9.0},
            "ANP-05": {"name": "Intermittent", "down_kbps": 15000, "up_kbps": 6000, "rtt_ms": 30, "jitter_ms": 5, "loss_pct": 0.0, "outage_durations": [5, 10, 15, 20]},
            "ANP-06": {"name": "Extreme", "down_kbps": 96, "up_kbps": 64, "rtt_ms": 650, "jitter_ms": 140, "loss_pct": 18.0},
        }
    )
