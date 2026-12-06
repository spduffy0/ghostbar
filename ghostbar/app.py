# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Sean Duffy

"""ghostbar: a top-bar (AppIndicator) front end for the CyberGhost CLI."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

try:
    gi.require_version("AyatanaAppIndicator3", "0.1")
    from gi.repository import AyatanaAppIndicator3 as AppIndicator  # noqa: E402
except (ValueError, ImportError):
    gi.require_version("AppIndicator3", "0.1")
    from gi.repository import AppIndicator3 as AppIndicator  # noqa: E402

from . import checks, cli, stats  # noqa: E402
from .picker import LocationPicker  # noqa: E402
from .store import Location, State, flag, load_server_cache, save_server_cache  # noqa: E402

APP_ID = "ghostbar"
ICON_DIR = Path(__file__).resolve().parent / "icons"
POLL_SECONDS = 2
IP_REFRESH_SECONDS = 300
AUTOSTART_FILE = Path.home() / ".config" / "autostart" / "ghostbar.desktop"
CRAWL_DELAY = 4      # seconds between city lookups
CRAWL_BACKOFF = 60   # wait after a failed (usually rate-limited) lookup
# Serialises CLI calls so a background crawl never competes with a connect.
CLI_LOCK = threading.Lock()

ICONS = {
    "disconnected": "ghostbar-disconnected",
    "connecting": "ghostbar-connecting",
    "disconnecting": "ghostbar-connecting",
    "connected": "ghostbar-connected",
}


def run_in_thread(fn, on_done=None, on_error=None):
    """Run fn() off the GTK thread; deliver the result back on it."""
    def worker():
        try:
            result = fn()
        except Exception as e:  # noqa: BLE001 - surface any failure to the user
            if on_error:
                GLib.idle_add(on_error, e)
            return
        if on_done:
            GLib.idle_add(on_done, result)
    threading.Thread(target=worker, daemon=True).start()


class GhostBar:
    def __init__(self) -> None:
        self.state = State.load()
        self.meter = stats.TrafficMeter()
        self.iface: str | None = stats.find_vpn_interface()
        self.phase = "connected" if self.iface else "disconnected"
        self.busy_target: Location | None = None
        self.ip_info: dict | None = None
        self.ip_fetched_at = 0.0
        self.countries: list[dict] = []
        self.cities: dict[str, list[dict]] = {}
        self.servers_loading = False
        self.servers_error: str | None = None
        self.picker: LocationPicker | None = None
        self.active_protocol: str | None = self._detect_protocol()
        self.issues: list[checks.Issue] = []

        if self.iface and not self.state.connected_since:
            self.state.connected_since = time.time()
        if not self.iface:
            self.state.connected_since = None

        self.indicator = AppIndicator.Indicator.new(
            APP_ID, ICONS[self.phase], AppIndicator.IndicatorCategory.APPLICATION_STATUS)
        self.indicator.set_icon_theme_path(str(ICON_DIR))
        self.indicator.set_status(AppIndicator.IndicatorStatus.ACTIVE)
        self.indicator.set_title("CyberGhost VPN")

        self._load_servers(force=False)
        self.rebuild_menu()
        self.tick()
        GLib.timeout_add_seconds(POLL_SECONDS, self.tick)
        if self.state.show_public_ip:
            self.refresh_ip()

    # ------------------------------------------------------------------ menu --

    def rebuild_menu(self) -> None:
        menu = Gtk.Menu()

        # Anything that would stop (or slow) a connection, with a fix.
        self.issues = checks.setup_issues(self.state.protocol)
        if self.issues:
            for issue in self.issues:
                self._item(menu, f"⚠  Setup: {issue.title}…",
                           lambda *_, i=issue: self.show_issue(i))
            menu.append(Gtk.SeparatorMenuItem())

        # Connection summary (read-only lines, updated by tick()).
        self.lbl_status = self._info(menu, "")
        self.lbl_ip = self._info(menu, "")
        self.lbl_time = self._info(menu, "")
        self.lbl_data = self._info(menu, "")

        self.item_disconnect = self._item(menu, "⏻  Disconnect", lambda *_: self.disconnect())
        menu.append(Gtk.SeparatorMenuItem())

        # Quick connect to the most recent location.
        if self.state.recents:
            last = self.state.recents[0]
            self._item(menu, f"⚡  Quick connect: {last.label()}",
                       lambda *_, l=last: self.connect(l))

        menu.append(self._favorites_menu())
        menu.append(self._recents_menu())
        menu.append(self._countries_menu())
        self._item(menu, "🔎  Choose location…", lambda *_: self.open_picker())
        menu.append(Gtk.SeparatorMenuItem())

        if self.state.current and self.phase == "connected":
            cur = self.state.current
            if self.state.is_favorite(cur):
                text = f"★  Remove {cur.label()} from favorites"
            else:
                text = f"☆  Add {cur.label()} to favorites"
            self._item(menu, text, lambda *_, l=cur: self.toggle_favorite(l))

        menu.append(self._settings_menu())
        self._item(menu, "Quit", lambda *_: Gtk.main_quit())

        menu.show_all()
        self.menu = menu
        self.indicator.set_menu(menu)
        self.update_labels()

    @staticmethod
    def _item(menu, label, callback, sensitive=True):
        it = Gtk.MenuItem(label=label)
        it.set_sensitive(sensitive)
        if callback:
            it.connect("activate", callback)
        menu.append(it)
        return it

    @staticmethod
    def _info(menu, label):
        it = Gtk.MenuItem(label=label)
        it.set_sensitive(False)
        menu.append(it)
        return it

    @staticmethod
    def _submenu(label):
        root = Gtk.MenuItem(label=label)
        sub = Gtk.Menu()
        root.set_submenu(sub)
        return root, sub

    def _favorites_menu(self):
        root, sub = self._submenu(f"★  Favorites ({len(self.state.favorites)})")
        if not self.state.favorites:
            self._info(sub, "No favorites yet. Star locations in")
            self._info(sub, "Choose location…, or star the current connection")
        for loc in self.state.favorites:
            self._item(sub, loc.label(), lambda *_, l=loc: self.connect(l))
        sub.append(Gtk.SeparatorMenuItem())
        self._item(sub, "Manage favorites…", lambda *_: self.open_picker())
        return root

    def _recents_menu(self):
        root, sub = self._submenu("🕘  Recent")
        if not self.state.recents:
            self._info(sub, "Nothing yet")
            return root
        for loc in self.state.recents:
            star = "★ " if self.state.is_favorite(loc) else ""
            self._item(sub, f"{star}{loc.label()}", lambda *_, l=loc: self.connect(l))
        sub.append(Gtk.SeparatorMenuItem())
        self._item(sub, "Clear recents", lambda *_: (self.state.clear_recents(), self.rebuild_menu()))
        return root

    def _countries_menu(self):
        # GNOME's top bar can't show a submenu inside a submenu, so this stays
        # one level deep: a country connects to its least-loaded city. City
        # choice lives in the picker window.
        stype = self.state.server_type
        title = "🌍  Countries" + ("  (P2P)" if stype == "torrent" else "")
        root, sub = self._submenu(title)
        if not self.countries:
            if self.servers_loading:
                self._info(sub, "Loading server list…")
            elif self.servers_error:
                self._info(sub, "Couldn't load the server list")
                self._item(sub, "Retry", lambda *_: self._load_servers(force=True))
            return root

        def pct(city):
            return f"  ({city['load']}%)" if city and city.get("load") is not None else ""

        indent = "  "  # em spaces survive GNOME's label handling
        for c in self.countries:
            code, name = c["code"], c["name"]
            loc = Location(code, name, None, stype)
            star = "★ " if self.state.is_favorite(loc) else ""
            cities = sorted(self.cities.get(code) or [],
                            key=lambda x: (x["load"] is None, x["load"] or 0))
            if len(cities) <= 1:
                city = cities[0] if cities else None
                where = f" · {city['name']}" if city else ""
                self._item(sub, f"{star}{flag(code)}  {name}{where}{pct(city)}",
                           lambda *_, l=loc: self.connect(l))
                continue
            # Several cities: country row picks the best, then one row per city.
            self._item(sub, f"{star}{flag(code)}  {name} — best city{pct(cities[0])}",
                       lambda *_, l=loc: self.connect(l))
            for city in cities:
                cloc = Location(code, name, city["name"], stype)
                cstar = "★ " if self.state.is_favorite(cloc) else ""
                self._item(sub, f"{indent}↳ {cstar}{city['name']}{pct(city)}",
                           lambda *_, l=cloc: self.connect(l))
        return root

    def _best_city(self, code: str) -> dict | None:
        cities = [c for c in self.cities.get(code) or [] if c["load"] is not None]
        return min(cities, key=lambda c: c["load"]) if cities else None

    def open_picker(self) -> None:
        if self.picker is None:
            self.picker = LocationPicker(self)
        self.picker.show_picker()

    def icon_path(self, phase: str) -> Path:
        return ICON_DIR / f"{ICONS[phase]}.svg"

    def _settings_menu(self):
        root, sub = self._submenu("⚙  Settings")

        self._info(sub, "Protocol")
        group = None
        for value, label in (("openvpn", "OpenVPN"), ("wireguard", "WireGuard")):
            it = Gtk.RadioMenuItem.new_with_label_from_widget(group, label)
            group = it
            it.set_active(self.state.protocol == value)
            it.connect("toggled", self._on_setting_radio, "protocol", value)
            sub.append(it)

        sub.append(Gtk.SeparatorMenuItem())
        self._info(sub, "Server type")
        group = None
        for value, label in (("traffic", "Standard"), ("torrent", "Torrent / P2P")):
            it = Gtk.RadioMenuItem.new_with_label_from_widget(group, label)
            group = it
            it.set_active(self.state.server_type == value)
            it.connect("toggled", self._on_setting_radio, "server_type", value)
            sub.append(it)

        sub.append(Gtk.SeparatorMenuItem())
        for attr, label in (("show_public_ip", "Show public IP (via ipinfo.io)"),
                            ("notifications", "Desktop notifications")):
            it = Gtk.CheckMenuItem(label=label)
            it.set_active(getattr(self.state, attr))
            it.connect("toggled", self._on_setting_check, attr)
            sub.append(it)

        it = Gtk.CheckMenuItem(label="Start at login")
        it.set_active(AUTOSTART_FILE.exists())
        it.connect("toggled", lambda w: self.set_autostart(w.get_active()))
        sub.append(it)

        sub.append(Gtk.SeparatorMenuItem())
        self._item(sub, "Refresh server list", lambda *_: self._load_servers(force=True))
        self._item(sub, "Check setup again", lambda *_: self.rebuild_menu())
        return root

    def _on_setting_radio(self, widget, attr, value):
        if not widget.get_active() or getattr(self.state, attr) == value:
            return
        setattr(self.state, attr, value)
        self.state.save()
        if attr == "server_type":
            self.countries, self.cities = [], {}
            self._load_servers(force=False)
            if self.picker:
                self.picker.reload()
        GLib.idle_add(self.rebuild_menu)

    def _on_setting_check(self, widget, attr):
        setattr(self.state, attr, widget.get_active())
        self.state.save()
        if attr == "show_public_ip":
            self.ip_info = None
            if widget.get_active():
                self.refresh_ip()
            self.update_labels()

    # --------------------------------------------------------- status updates --

    def tick(self) -> bool:
        iface = stats.find_vpn_interface()
        self.meter.poll(iface)
        was_up = self.iface is not None
        self.iface = iface

        if self.phase in ("connected", "disconnected"):
            if iface and not was_up:
                # Connected outside ghostbar (e.g. from the terminal).
                self.phase = "connected"
                self.state.connected_since = self.state.connected_since or time.time()
                self.state.save()
                self._on_phase_change()
            elif not iface and was_up:
                self.phase = "disconnected"
                self.state.connected_since = None
                self.state.save()
                self._notify("VPN disconnected", "Your traffic is no longer protected.")
                self._on_phase_change()

        if (self.state.show_public_ip and self.phase in ("connected", "disconnected")
                and time.time() - self.ip_fetched_at > IP_REFRESH_SECONDS):
            self.refresh_ip()

        self.update_labels()
        return True

    def _on_phase_change(self) -> None:
        if self.phase == "disconnected":
            self.active_protocol = None
        elif self.phase == "connected" and not self.active_protocol:
            self.active_protocol = self._detect_protocol()
        self.indicator.set_icon_full(ICONS[self.phase], self.phase)
        self.ip_info = None
        if self.state.show_public_ip and self.phase in ("connected", "disconnected"):
            self.refresh_ip()
        self.rebuild_menu()

    def update_labels(self) -> None:
        cur = self.state.current
        if self.phase == "connected":
            where = cur.label() if cur else "(started outside ghostbar)"
            status = f"● Connected — {where}"
        elif self.phase == "connecting":
            status = f"◌ Connecting to {self.busy_target.label() if self.busy_target else '…'}"
        elif self.phase == "disconnecting":
            status = "◌ Disconnecting…"
        else:
            status = "○ Not connected"
        self.lbl_status.set_label(status)

        ip_text = ""
        if self.state.show_public_ip:
            if self.ip_info:
                place = ", ".join(x for x in (self.ip_info.get("city"), self.ip_info.get("country")) if x)
                ip_text = f"     IP {self.ip_info.get('ip', '?')}" + (f"  ·  {place}" if place else "")
            elif self.phase in ("connected", "disconnected"):
                ip_text = "     IP: checking…"
        self._set_info(self.lbl_ip, ip_text)

        if self.phase == "connected":
            since = self.state.connected_since
            dur = stats.human_duration(time.time() - since) if since else "—"
            proto = self._proto_name(self.active_protocol) if self.active_protocol else "?"
            self._set_info(self.lbl_time, f"     Up {dur}  ·  {self.iface or ''}  ·  {proto}")
            self._set_info(
                self.lbl_data,
                f"     ↓ {stats.human_bytes(self.meter.rx_rate)}/s  ↑ {stats.human_bytes(self.meter.tx_rate)}/s"
                f"   (total ↓ {stats.human_bytes(self.meter.rx_total)}  ↑ {stats.human_bytes(self.meter.tx_total)})")
        else:
            self._set_info(self.lbl_time, "")
            self._set_info(self.lbl_data, "")

        self.item_disconnect.set_visible(self.phase == "connected")
        if getattr(self, "_shown_icon", None) != ICONS[self.phase]:
            self._shown_icon = ICONS[self.phase]
            self.indicator.set_icon_full(ICONS[self.phase], self.phase)
        self.indicator.set_title(status)

    @staticmethod
    def _set_info(item, text):
        item.set_label(text)
        item.set_visible(bool(text))

    def refresh_ip(self) -> None:
        self.ip_fetched_at = time.time()

        def done(info):
            self.ip_info = info
            self.update_labels()
        run_in_thread(stats.fetch_public_ip, done)

    # ----------------------------------------------------------------- actions --

    def connect(self, loc: Location) -> None:
        if self.phase in ("connecting", "disconnecting"):
            return
        self.phase = "connecting"
        self.busy_target = loc
        self.update_labels()
        wanted = self.state.protocol
        # Don't even try WireGuard when we know it can't work here.
        wg_ok = wanted == "wireguard" and not any(
            i.title in ("Install WireGuard tools", "Allow WireGuard (AppArmor)")
            for i in checks.setup_issues("wireguard"))
        first = wanted if wanted == "openvpn" or wg_ok else "openvpn"
        best = self._best_city(loc.country_code) if not loc.city else None
        city_arg = loc.city or (best["name"] if best else None)

        def attempt(protocol):
            try:
                out = cli.connect(loc.country_code, city_arg,
                                  server_type=loc.server_type, protocol=protocol)
            except cli.CliError as e:
                if "JSONDecodeError" in str(e):
                    raise cli.CliError("CyberGhost's servers are rate-limiting requests. "
                                       "Try again in a minute.") from e
                raise
            if not self._wait_for_iface(True, 20):
                raise cli.CliError("The VPN did not come up.\n" + out.strip()[-400:])

        def work():
            with CLI_LOCK:
                if stats.find_vpn_interface():
                    cli.stop()
                    self._wait_for_iface(False, 15)
                try:
                    attempt(first)
                    return first, None
                except cli.CliError as e:
                    if first != "wireguard" or "rate-limiting" in str(e):
                        raise
                    wg_error = str(e)
                # WireGuard failed: still get the user connected, with OpenVPN.
                attempt("openvpn")
                return "openvpn", wg_error

        def done(result):
            used, wg_error = result
            self.phase = "connected"
            self.busy_target = None
            self.iface = stats.find_vpn_interface()
            self.active_protocol = used
            self.state.current = loc
            self.state.connected_since = time.time()
            self.state.push_recent(loc)
            if used != wanted:
                why = (f"WireGuard failed ({wg_error})." if wg_error
                       else "WireGuard isn't set up on this computer yet.")
                self._notify("VPN connected with OpenVPN (slower)",
                             f"{loc.label()}\n{why} See ⚠ Setup in the menu.")
            else:
                self._notify("VPN connected", f"{loc.label()} · {self._proto_name(used)}")
            self._on_phase_change()

        def fail(err):
            self.busy_target = None
            self.iface = stats.find_vpn_interface()
            self.phase = "connected" if self.iface else "disconnected"
            hint = "\nSee ⚠ Setup in the menu." if self.issues else ""
            self._notify("Connection failed", str(err)[-300:] + hint, urgent=True)
            self._on_phase_change()

        run_in_thread(work, done, fail)

    def disconnect(self) -> None:
        if self.phase != "connected":
            return
        self.phase = "disconnecting"
        self.update_labels()

        def work():
            with CLI_LOCK:
                out = cli.stop()
            self._wait_for_iface(False, 15)
            return out

        def done(_):
            self.iface = stats.find_vpn_interface()
            self.phase = "connected" if self.iface else "disconnected"
            self.state.connected_since = None if not self.iface else self.state.connected_since
            self.state.save()
            if not self.iface:
                self._notify("VPN disconnected", "")
            self._on_phase_change()

        def fail(err):
            self.phase = "connected" if stats.find_vpn_interface() else "disconnected"
            self._notify("Disconnect failed", str(err)[-300:], urgent=True)
            self._on_phase_change()

        run_in_thread(work, done, fail)

    @staticmethod
    def _wait_for_iface(up: bool, timeout: float) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            if bool(stats.find_vpn_interface()) == up:
                return True
            time.sleep(0.5)
        return False

    @staticmethod
    def _proto_name(p: str | None) -> str:
        return {"wireguard": "WireGuard", "openvpn": "OpenVPN"}.get(p or "", p or "?")

    @staticmethod
    def _detect_protocol() -> str | None:
        iface = stats.find_vpn_interface()
        if not iface:
            return None
        return "wireguard" if stats.is_wireguard(iface) else "openvpn"

    def show_issue(self, issue: "checks.Issue") -> None:
        dlg = Gtk.MessageDialog(message_type=Gtk.MessageType.WARNING,
                                buttons=Gtk.ButtonsType.NONE, text=issue.title)
        dlg.set_title("ghostbar setup")
        dlg.format_secondary_text(issue.detail + ("\n\nRun this in a terminal:" if issue.command else ""))
        area = dlg.get_message_area()
        if issue.command:
            entry = Gtk.Entry(text=issue.command, editable=False)
            entry.set_width_chars(min(len(issue.command), 70))
            area.pack_start(entry, False, False, 0)
            copy = dlg.add_button("Copy command", 1)
            copy.connect("clicked", lambda *_: Gtk.Clipboard.get(
                Gdk.SELECTION_CLIPBOARD).set_text(issue.command, -1))
        dlg.add_button("Check again", 2)
        dlg.add_button("Close", Gtk.ResponseType.CLOSE)
        dlg.show_all()

        def on_response(d, resp):
            if resp == 1:
                return  # keep the dialog open after copying
            d.destroy()
            if resp == 2:
                self.rebuild_menu()
                still = [i for i in self.issues if i.title == issue.title]
                self._notify("Still needs attention" if still else "Fixed",
                             issue.title)
        dlg.connect("response", on_response)

    def toggle_favorite(self, loc: Location) -> None:
        added = self.state.toggle_favorite(loc)
        self._notify("Added to favorites" if added else "Removed from favorites", loc.label())
        self.rebuild_menu()
        if self.picker:
            self.picker.refresh_stars()

    # ------------------------------------------------------------ server list --

    def _load_servers(self, force: bool) -> None:
        stype = self.state.server_type
        data, fresh = load_server_cache(stype)
        if data and len(data.get("cities", {})) < 0.9 * len(data.get("countries", [])):
            fresh = False  # an earlier crawl was cut short; finish it
        if data:
            self.countries = data.get("countries", [])
            self.cities = data.get("cities", {})
        if (fresh and not force) or self.servers_loading:
            return
        self.servers_loading = True
        self.servers_error = None
        if hasattr(self, "menu"):
            self.rebuild_menu()

        old_cities = dict(self.cities)

        def work():
            with CLI_LOCK:
                countries = [{"code": c.code, "name": c.name} for c in cli.list_countries(stype)]
            countries.sort(key=lambda c: c["name"])
            # Show the countries right away; cities fill in as they arrive.
            # CyberGhost's API rate-limits bursts, so crawl gently, back off on
            # errors, and keep the previous city data for anything that fails.
            cities = {k: v for k, v in old_cities.items()
                      if any(c["code"] == k for c in countries)}
            GLib.idle_add(self._set_servers, stype, countries, dict(cities))
            for i, c in enumerate(countries, 1):
                for attempt in range(3):
                    time.sleep(CRAWL_DELAY if attempt == 0 else CRAWL_BACKOFF)
                    try:
                        with CLI_LOCK:
                            found = cli.list_cities(c["code"], stype)
                        cities[c["code"]] = [
                            {"name": x.name, "instances": x.instances, "load": x.load}
                            for x in found]
                        break
                    except cli.CliError:
                        continue
                if i % 10 == 0:
                    save_server_cache(stype, {"countries": countries, "cities": cities})
                    GLib.idle_add(self._set_servers, stype, countries, dict(cities))
            data = {"countries": countries, "cities": cities}
            save_server_cache(stype, data)
            return stype, data

        def done(result):
            stype_done, data = result
            self.servers_loading = False
            if stype_done == self.state.server_type:
                self.countries, self.cities = data["countries"], data["cities"]
            self.rebuild_menu()
            if self.picker:
                self.picker.reload()

        def fail(err):
            self.servers_loading = False
            self.servers_error = str(err)
            self.rebuild_menu()

        run_in_thread(work, done, fail)

    def _set_servers(self, stype, countries, cities):
        if stype == self.state.server_type:
            self.countries, self.cities = countries, cities
            self.rebuild_menu()
            if self.picker:
                self.picker.reload()

    # ------------------------------------------------------------------- misc --

    def _notify(self, title: str, body: str, urgent: bool = False) -> None:
        if not self.state.notifications or not shutil.which("notify-send"):
            return
        args = ["notify-send", "-a", "ghostbar", "-i", str(ICON_DIR / f"{ICONS[self.phase]}.svg")]
        if urgent:
            args += ["-u", "critical"]
        subprocess.Popen([*args, title, body], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def set_autostart(self, enabled: bool) -> None:
        if not enabled:
            AUTOSTART_FILE.unlink(missing_ok=True)
            return
        launcher = shutil.which("ghostbar")
        if launcher:
            exec_line = launcher
        else:
            pkg_parent = Path(__file__).resolve().parent.parent
            exec_line = f"env PYTHONPATH={pkg_parent} {sys.executable} -m ghostbar"
        AUTOSTART_FILE.parent.mkdir(parents=True, exist_ok=True)
        AUTOSTART_FILE.write_text(
            "[Desktop Entry]\nType=Application\nName=ghostbar\n"
            "Comment=CyberGhost VPN in the top bar\n"
            f"Exec={exec_line}\nIcon={ICON_DIR / 'ghostbar-connected.svg'}\n"
            "X-GNOME-Autostart-enabled=true\nX-GNOME-Autostart-Delay=5\n")


def main() -> None:
    if not os.path.exists(cli.CG_BIN):
        print("cyberghostvpn not found; install the CyberGhost CLI first.", file=sys.stderr)
        sys.exit(1)
    # Single instance: a second launch just exits.
    import fcntl
    lock_dir = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/ghostbar-{os.getuid()}")
    lock_dir.mkdir(parents=True, exist_ok=True)
    global _LOCK  # keep the file (and its lock) open for the process lifetime
    _LOCK = open(lock_dir / "ghostbar.lock", "w")
    try:
        fcntl.flock(_LOCK, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("ghostbar is already running.", file=sys.stderr)
        sys.exit(0)
    GhostBar()
    import signal
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    Gtk.main()
