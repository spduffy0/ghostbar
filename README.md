# ghostbar

A top-bar (AppIndicator) menu for the **CyberGhost VPN** Linux CLI on Ubuntu/Debian.
CyberGhost ships only a command-line client on Linux; ghostbar puts it in the GNOME top bar.

> **Unofficial.** ghostbar is an independent project. It is not affiliated with,
> endorsed by, or supported by CyberGhost. It drives the official `cyberghostvpn`
> command you already have installed, and it doesn't include or modify any CyberGhost software.

## Features

- **Status icon**: a green, amber, or grey shield for connected, busy, or off.
- **Connection info**: where you're connected, your public IP and its location, uptime,
  the interface and protocol, live ↓/↑ speed, and session data totals.
- **Disconnect** button.
- **⚡ Quick connect**: reconnects to the last location in one click.
- **★ Favorites**: favorite a country or a city (from Choose location…) or the exact city you're
  connected to (from the main menu).
- **🕘 Recent**: your last 8 locations.
- **🌍 Countries**: every country with a flag and load %. Countries with several cities (US, UK,
  Germany, …) list each city indented beneath them; the country row picks the least-busy one.
- **🔎 Choose location…**: a searchable window where countries expand into cities with
  their load. Double-click to connect, or click ☆ to favorite. (GNOME's top bar can't show a
  submenu inside a submenu, so city choice lives here.)
- **⚠ Setup checks**: if something would stop you connecting (CyberGhost account not set up,
  helper not installed, WireGuard blocked), the menu says so at the top. Clicking it
  explains the problem and gives you the command to fix it.
- **Settings**: WireGuard (default) or OpenVPN, standard or torrent/P2P servers, public-IP lookup,
  notifications, and start at login.

The server list is cached in `~/.cache/ghostbar` and refreshed every 24 h.
Favorites, recents, and settings are stored in `~/.config/ghostbar/state.json`.

## Install

Prerequisites: the CyberGhost CLI, already set up with `sudo cyberghostvpn --setup`.
On Ubuntu, the "Ubuntu AppIndicators" GNOME extension must also be enabled (it is by default).

```bash
./install.sh
gtk-launch ghostbar   # or open "ghostbar" from the app grid
```

`gtk-launch` (or `setsid -f ghostbar`) starts it detached, so closing the terminal won't
close it. Turn on **Settings → Start at login** to have it start with your session.
Only one copy runs at a time.

`install.sh`:
1. installs any missing packages (`python3-gi`, `gir1.2-ayatanaappindicator3-0.1`, `libnotify-bin`);
2. copies the app to `~/.local/share/ghostbar` and adds a `ghostbar` launcher in `~/.local/bin`;
3. installs `helper/ghostbar-helper` as root to `/usr/local/libexec/`;
4. on Ubuntu 25.10 and later, adds the AppArmor rules WireGuard needs (see below);
5. optionally adds a sudoers rule so **only that helper** runs without a password.
   If you say no, you get a polkit password prompt on each connect or disconnect.

To run from the source tree instead, use `python3 -m ghostbar`. Step 3 is still needed to connect.

Uninstall with `./uninstall.sh`.

## WireGuard vs OpenVPN

With CyberGhost, WireGuard is much faster than OpenVPN. Measured on the same machine and server:

| | Chicago (13 ms away) | Amsterdam (103 ms away) |
|---|---|---|
| OpenVPN | 87 down / 93 up Mbit/s | 54 / 32 |
| WireGuard | 255 / 370 | 190 / 126 |

ghostbar uses WireGuard by default. If WireGuard can't connect, ghostbar falls back to OpenVPN
so you still get online, and it tells you why.

**Ubuntu 25.10+ and AppArmor.** These releases ship an AppArmor profile that confines
`wg-quick`. CyberGhost's WireGuard configs set DNS with a hook that copies and rewrites
`/etc/resolv.conf`, which that profile blocks, so the tunnel drops instantly and the CLI says
`cannot connect to server`. `install.sh` adds a small managed block to
`/etc/apparmor.d/local/wg-quick` ([the rules](extras/apparmor/wg-quick-cyberghost)) that allows
only that, and `uninstall.sh` removes it.

## How it works

| Need | Source |
|---|---|
| countries / cities / load | `cyberghostvpn --traffic\|--torrent --country-code [cc]` (no root) |
| connect / disconnect | `ghostbar-helper` → `cyberghostvpn … --connect` / `--stop` (root) |
| connected? | a VPN tunnel interface (`tun0`, ovpn-dco or WireGuard) in `/sys/class/net` |
| speed / totals | `/sys/class/net/<iface>/statistics/{rx,tx}_bytes` |
| public IP | `https://ipinfo.io/json` (can be turned off in Settings) |

The helper accepts only `connect`, `stop`, and `status`. It checks every argument against a
strict pattern (2-letter country code, plain city and server names) before calling
`/usr/bin/cyberghostvpn`.

## Layout

```
ghostbar/app.py     tray menu + state machine
ghostbar/picker.py  searchable country/city window
ghostbar/cli.py     cyberghostvpn wrapper / table parser
ghostbar/stats.py   interface detection, traffic meter, public IP
ghostbar/store.py   favorites, recents, settings, server cache
ghostbar/icons/     status icons
helper/             root helper
extras/apparmor/    AppArmor rules for wg-quick on Ubuntu 25.10+
ghostbar/checks.py  setup checks shown in the menu
```

## License

ghostbar is released under the [MIT License](LICENSE). Copyright (c) 2026 Sean Duffy.

Each source file has an `SPDX-License-Identifier: MIT` header. That includes the status icons,
which are original artwork made for this project.

## Trademarks

"CyberGhost" is a trademark of its respective owner. It is used here only to describe what
this software works with. The ghostbar name and icons are not CyberGhost branding.

## Third-party components

ghostbar uses these at runtime. None of them are bundled with or distributed in this repository:

| Component | Used for | License |
|---|---|---|
| CyberGhost VPN CLI (`cyberghostvpn`) | all VPN operations | proprietary; install from CyberGhost |
| Python 3 | runtime | PSF License |
| PyGObject | GTK bindings | LGPL-2.1-or-later |
| GTK 3 | menus and the picker window | LGPL-2.1-or-later |
| libayatana-appindicator | top-bar icon | LGPL-2.1 / LGPL-3.0 |
| libnotify (`notify-send`) | desktop notifications | LGPL-2.1-or-later |
| ipinfo.io | optional public-IP lookup | online service, subject to its own terms |

## Credits

Written by Sean Duffy, with development assistance from Claude (Anthropic).

