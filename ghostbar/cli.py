# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Sean Duffy

"""Thin wrapper around the official `cyberghostvpn` command-line client.

Listing countries/cities works as the normal user. Connecting and stopping
need root, so those go through the small validated helper installed by
install.sh (via a NOPASSWD sudoers rule, falling back to pkexec).
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass

CG_BIN = shutil.which("cyberghostvpn") or "/usr/bin/cyberghostvpn"
HELPER = "/usr/local/libexec/ghostbar-helper"

LIST_TIMEOUT = 45
CONNECT_TIMEOUT = 120


class CliError(RuntimeError):
    pass


@dataclass
class Country:
    code: str
    name: str


@dataclass
class City:
    name: str
    instances: int
    load: int | None  # percent


def _run(args: list[str], timeout: int) -> str:
    try:
        proc = subprocess.run(
            args, capture_output=True, text=True, timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as e:
        raise CliError(f"Timed out after {timeout}s: {' '.join(args)}") from e
    except FileNotFoundError as e:
        raise CliError(f"Not found: {args[0]}") from e
    out = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0:
        raise CliError(out.strip() or f"exit code {proc.returncode}")
    return out


def parse_table(text: str) -> list[list[str]]:
    """Parse the ASCII tables the CLI prints, dropping the header row."""
    rows: list[list[str]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if cells and cells[0] == "No.":
            continue
        rows.append(cells)
    return rows


def _type_flag(server_type: str) -> list[str]:
    return ["--torrent"] if server_type == "torrent" else ["--traffic"]


def list_countries(server_type: str = "traffic") -> list[Country]:
    out = _run([CG_BIN, *_type_flag(server_type), "--country-code"], LIST_TIMEOUT)
    countries = []
    for row in parse_table(out):
        if len(row) >= 3 and len(row[2]) == 2:
            countries.append(Country(code=row[2].upper(), name=row[1]))
    if not countries:
        raise CliError("Could not read the country list:\n" + out.strip())
    return countries


def list_cities(country_code: str, server_type: str = "traffic") -> list[City]:
    out = _run(
        [CG_BIN, *_type_flag(server_type), "--country-code", country_code.lower()],
        LIST_TIMEOUT,
    )
    cities = []
    for row in parse_table(out):
        if len(row) < 4:
            continue
        try:
            instances = int(row[2])
        except ValueError:
            instances = 0
        load = row[3].rstrip("%")
        cities.append(City(row[1], instances, int(load) if load.isdigit() else None))
    return cities


def status_text() -> str:
    return _run([CG_BIN, "--status"], LIST_TIMEOUT).strip()


# --- privileged actions -------------------------------------------------------

def helper_installed() -> bool:
    return os.path.isfile(HELPER) and os.access(HELPER, os.X_OK)


def _run_privileged(helper_args: list[str], timeout: int) -> str:
    if not helper_installed():
        raise CliError(
            "The privileged helper is not installed.\n"
            "Run ./install.sh from the ghostbar folder once."
        )
    try:
        return _run(["sudo", "-n", HELPER, *helper_args], timeout)
    except CliError as e:
        msg = str(e).lower()
        if "password" not in msg and "authentication is required" not in msg:
            raise
    # No sudoers rule: ask for the password through polkit instead.
    return _run(["pkexec", HELPER, *helper_args], timeout)


def connect(country_code: str, city: str | None = None, server: str | None = None,
            server_type: str = "traffic", protocol: str = "wireguard") -> str:
    args = ["connect", "--protocol", protocol, "--type", server_type,
            "--country", country_code.lower()]
    if city:
        args += ["--city", city]
    if server:
        args += ["--server", server]
    out = _run_privileged(args, CONNECT_TIMEOUT)
    # The CLI exits 0 even when the connection fails, so read what it said.
    if "established" not in out.lower():
        for line in out.splitlines():
            if "error" in line.lower() or "cannot" in line.lower():
                raise CliError(line.strip())
    return out


def stop() -> str:
    return _run_privileged(["stop"], LIST_TIMEOUT)
