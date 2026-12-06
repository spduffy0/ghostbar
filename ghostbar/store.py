# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Sean Duffy

"""Persistent settings, favorites, recents, and the server-list cache."""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "ghostbar"
CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "ghostbar"
STATE_FILE = CONFIG_DIR / "state.json"

MAX_RECENTS = 8
CACHE_MAX_AGE = 24 * 3600


def flag(code: str) -> str:
    code = code.upper()
    if len(code) != 2 or not code.isalpha():
        return "🏳"
    return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in code)


@dataclass(frozen=True)
class Location:
    country_code: str
    country_name: str
    city: str | None = None
    server_type: str = "traffic"

    @property
    def key(self) -> tuple:
        return (self.country_code.upper(), (self.city or "").lower(), self.server_type)

    def label(self) -> str:
        text = f"{flag(self.country_code)}  {self.country_name}"
        if self.city:
            text += f" · {self.city}"
        if self.server_type == "torrent":
            text += "  (P2P)"
        return text


@dataclass
class State:
    protocol: str = "wireguard"  # much faster than OpenVPN with CyberGhost
    server_type: str = "traffic"
    show_public_ip: bool = True
    notifications: bool = True
    favorites: list[Location] = field(default_factory=list)
    recents: list[Location] = field(default_factory=list)
    # What ghostbar last asked to connect to (so we can label the connection).
    current: Location | None = None
    connected_since: float | None = None

    # --- persistence ---
    @classmethod
    def load(cls) -> "State":
        try:
            raw = json.loads(STATE_FILE.read_text())
        except (OSError, ValueError):
            return cls()
        st = cls()
        for k in ("protocol", "server_type", "show_public_ip", "notifications",
                  "connected_since"):
            if k in raw:
                setattr(st, k, raw[k])
        st.favorites = [Location(**d) for d in raw.get("favorites", [])]
        st.recents = [Location(**d) for d in raw.get("recents", [])]
        if raw.get("current"):
            st.current = Location(**raw["current"])
        return st

    def save(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        data = asdict(self)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False))
        tmp.replace(STATE_FILE)

    # --- favorites / recents ---
    def is_favorite(self, loc: Location) -> bool:
        return any(f.key == loc.key for f in self.favorites)

    def toggle_favorite(self, loc: Location) -> bool:
        if self.is_favorite(loc):
            self.favorites = [f for f in self.favorites if f.key != loc.key]
            added = False
        else:
            self.favorites.append(loc)
            self.favorites.sort(key=lambda l: (l.country_name, l.city or ""))
            added = True
        self.save()
        return added

    def push_recent(self, loc: Location) -> None:
        self.recents = [loc] + [r for r in self.recents if r.key != loc.key]
        del self.recents[MAX_RECENTS:]
        self.save()

    def clear_recents(self) -> None:
        self.recents = []
        self.save()


# --- server list cache ----------------------------------------------------------

def _cache_file(server_type: str) -> Path:
    return CACHE_DIR / f"servers-{server_type}.json"


def load_server_cache(server_type: str) -> tuple[dict | None, bool]:
    """Return (data, is_fresh). data = {"countries": [...], "cities": {code: [...]}}"""
    path = _cache_file(server_type)
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None, False
    fresh = time.time() - data.get("fetched", 0) < CACHE_MAX_AGE
    return data, fresh


def save_server_cache(server_type: str, data: dict) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    data["fetched"] = time.time()
    path = _cache_file(server_type)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    tmp.replace(path)
