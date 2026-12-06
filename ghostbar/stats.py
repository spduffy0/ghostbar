# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Sean Duffy

"""Connection detection and traffic statistics, read straight from sysfs."""

from __future__ import annotations

import json
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

SYS_NET = Path("/sys/class/net")
VPN_DEVTYPES = {"wireguard", "ovpn"}


def find_vpn_interface() -> str | None:
    """Return the name of an active VPN tunnel interface, if any.

    CyberGhost's OpenVPN mode uses tun0 (ovpn-dco); WireGuard mode creates a
    wireguard device. We look for either.
    """
    try:
        ifaces = sorted(p.name for p in SYS_NET.iterdir())
    except OSError:
        return None
    for name in ifaces:
        base = SYS_NET / name
        devtype = ""
        try:
            for line in (base / "uevent").read_text().splitlines():
                if line.startswith("DEVTYPE="):
                    devtype = line.split("=", 1)[1]
        except OSError:
            pass
        if devtype in VPN_DEVTYPES or (base / "tun_flags").exists() or name.startswith("tun"):
            return name
    return None


def is_wireguard(iface: str) -> bool:
    try:
        return "DEVTYPE=wireguard" in (SYS_NET / iface / "uevent").read_text()
    except OSError:
        return False


def _read_int(path: Path) -> int:
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return 0


@dataclass
class Sample:
    rx: int
    tx: int
    t: float


class TrafficMeter:
    """Tracks totals and rates for one interface across polls."""

    def __init__(self) -> None:
        self.iface: str | None = None
        self.start: Sample | None = None
        self.last: Sample | None = None
        self.rx_rate = 0.0
        self.tx_rate = 0.0

    def poll(self, iface: str | None) -> None:
        if iface != self.iface:
            self.iface, self.start, self.last = iface, None, None
            self.rx_rate = self.tx_rate = 0.0
        if not iface:
            return
        stats = SYS_NET / iface / "statistics"
        s = Sample(_read_int(stats / "rx_bytes"), _read_int(stats / "tx_bytes"), time.monotonic())
        if self.start is None:
            self.start = s
        if self.last is not None and s.t > self.last.t:
            dt = s.t - self.last.t
            self.rx_rate = max(0, s.rx - self.last.rx) / dt
            self.tx_rate = max(0, s.tx - self.last.tx) / dt
        self.last = s

    @property
    def rx_total(self) -> int:
        return self.last.rx if self.last else 0

    @property
    def tx_total(self) -> int:
        return self.last.tx if self.last else 0


def human_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def human_duration(seconds: float) -> str:
    s = int(max(0, seconds))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}"


def fetch_public_ip(timeout: float = 6.0) -> dict | None:
    """Ask ipinfo.io what our public address looks like (ip, city, country, org)."""
    req = urllib.request.Request("https://ipinfo.io/json", headers={"User-Agent": "ghostbar"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except Exception:
        return None
