# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Sean Duffy

"""Setup checks: find what would stop a connection and say how to fix it."""

from __future__ import annotations

import configparser
import shutil
from dataclasses import dataclass
from pathlib import Path

from . import cli

APPARMOR_PROFILE = Path("/etc/apparmor.d/wg-quick")
APPARMOR_LOCAL = Path("/etc/apparmor.d/local/wg-quick")
# Shipped next to the package in both the source tree and the installed copy.
APPARMOR_RULES = Path(__file__).resolve().parent.parent / "extras" / "apparmor" / "wg-quick-cyberghost"


@dataclass
class Issue:
    title: str     # short menu label
    detail: str    # explanation for the dialog
    command: str   # what to run to fix it ("" if none)
    blocks_all: bool = False  # True if no connection can work until fixed


def _account_configured() -> bool:
    cfg = Path.home() / ".cyberghost" / "config.ini"
    parser = configparser.ConfigParser()
    try:
        parser.read(cfg)
        return bool(parser.get("account", "username", fallback="").strip())
    except (OSError, configparser.Error):
        return False


def wireguard_blocked_by_apparmor() -> bool:
    """Ubuntu 25.10+ confines wg-quick; CyberGhost's DNS hook needs extra rules."""
    if not APPARMOR_PROFILE.exists():
        return False
    try:
        return "gnucp" not in APPARMOR_LOCAL.read_text()
    except OSError:
        return True  # no local additions yet


def apparmor_fix_command() -> str:
    reload = "sudo apparmor_parser -r /etc/apparmor.d/wg-quick"
    if APPARMOR_LOCAL.exists():
        # Don't clobber someone's existing local rules; append ours.
        return f"sudo tee -a {APPARMOR_LOCAL} < '{APPARMOR_RULES}' >/dev/null && {reload}"
    return f"sudo install -m 0644 '{APPARMOR_RULES}' {APPARMOR_LOCAL} && {reload}"


def setup_issues(protocol: str) -> list[Issue]:
    issues: list[Issue] = []
    if not _account_configured():
        issues.append(Issue(
            "Sign in to CyberGhost",
            "The CyberGhost CLI isn't set up with your account yet. Run its setup once "
            "and enter your CyberGhost username and password when asked.",
            "sudo cyberghostvpn --setup", blocks_all=True))
    if not cli.helper_installed():
        issues.append(Issue(
            "Install ghostbar's helper",
            "Connecting needs root. ghostbar uses a small helper for that, installed by "
            "install.sh from the ghostbar folder.",
            "./install.sh", blocks_all=True))
    if protocol == "wireguard":
        if not shutil.which("wg-quick"):
            issues.append(Issue(
                "Install WireGuard tools",
                "WireGuard is selected but wireguard-tools isn't installed. ghostbar will "
                "use OpenVPN (slower) until it is.",
                "sudo apt install wireguard-tools"))
        elif wireguard_blocked_by_apparmor():
            issues.append(Issue(
                "Allow WireGuard (AppArmor)",
                "This Ubuntu release confines wg-quick with AppArmor, which blocks the DNS "
                "step in CyberGhost's WireGuard setup, so WireGuard connections drop "
                "immediately. ghostbar will use OpenVPN (slower) until this one-time fix "
                "is applied. It only lets wg-quick update /etc/resolv.conf.",
                apparmor_fix_command()))
    return issues
