#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Sean Duffy
# Install ghostbar for the current user, plus the small root helper that
# lets it connect/disconnect without a password prompt every time.
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
USER_NAME="$(id -un)"
APP_DIR="$HOME/.local/share/ghostbar"
BIN="$HOME/.local/bin/ghostbar"
HELPER=/usr/local/libexec/ghostbar-helper
SUDOERS=/etc/sudoers.d/ghostbar

if [[ $EUID -eq 0 ]]; then
    echo "Run this as your normal user (it will ask for sudo when needed)." >&2
    exit 1
fi

command -v cyberghostvpn >/dev/null || { echo "cyberghostvpn CLI not found." >&2; exit 1; }

echo "==> Checking dependencies"
missing=()
python3 -c "import gi; gi.require_version('Gtk','3.0')" 2>/dev/null || missing+=(python3-gi gir1.2-gtk-3.0)
python3 -c "import gi; gi.require_version('AyatanaAppIndicator3','0.1')" 2>/dev/null \
    || missing+=(gir1.2-ayatanaappindicator3-0.1)
command -v notify-send >/dev/null || missing+=(libnotify-bin)
if (( ${#missing[@]} )); then
    echo "    installing: ${missing[*]}"
    sudo apt-get install -y "${missing[@]}"
fi

echo "==> Installing app to $APP_DIR"
rm -rf "$APP_DIR"
mkdir -p "$APP_DIR" "$(dirname "$BIN")" "$HOME/.local/share/applications"
cp -r "$SRC/ghostbar" "$APP_DIR/"
cp -r "$SRC/extras" "$APP_DIR/"
find "$APP_DIR" -name __pycache__ -prune -exec rm -rf {} +
cat > "$BIN" <<LAUNCH
#!/bin/sh
PYTHONPATH="$APP_DIR\${PYTHONPATH:+:\$PYTHONPATH}" exec /usr/bin/python3 -m ghostbar "\$@"
LAUNCH
chmod +x "$BIN"

cat > "$HOME/.local/share/applications/ghostbar.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=ghostbar
Comment=CyberGhost VPN in the top bar
Exec=$BIN
Icon=$APP_DIR/ghostbar/icons/ghostbar-connected.svg
Categories=Network;
DESK

echo "==> Installing root helper to $HELPER (needs sudo)"
sudo install -D -o root -g root -m 0755 "$SRC/helper/ghostbar-helper" "$HELPER"

echo
read -r -p "Allow connect/disconnect without a password (sudoers rule for the helper only)? [Y/n] " ans
if [[ ! "$ans" =~ ^[Nn] ]]; then
    tmp="$(mktemp)"
    echo "$USER_NAME ALL=(root) NOPASSWD: $HELPER" > "$tmp"
    if sudo visudo -cf "$tmp" >/dev/null; then
        sudo install -o root -g root -m 0440 "$tmp" "$SUDOERS"
        echo "    added $SUDOERS"
    else
        echo "    sudoers rule failed validation; skipped (you'll get a password prompt instead)"
    fi
    rm -f "$tmp"
else
    echo "    skipped: you'll be asked for your password via polkit on each connect"
fi

# Ubuntu 25.10+ confines wg-quick with AppArmor, which blocks the DNS hook in
# CyberGhost's WireGuard configs (the tunnel drops instantly). Add the rules it needs.
AA_PROFILE=/etc/apparmor.d/wg-quick
AA_LOCAL=/etc/apparmor.d/local/wg-quick
if [[ -f "$AA_PROFILE" ]] && command -v apparmor_parser >/dev/null; then
    if sudo grep -q ">>> ghostbar" "$AA_LOCAL" 2>/dev/null; then
        echo "==> AppArmor rules for WireGuard already installed"
    else
        echo "==> Allowing CyberGhost's WireGuard DNS setup in AppArmor ($AA_LOCAL)"
        if sudo grep -q "CyberGhost's WireGuard config" "$AA_LOCAL" 2>/dev/null; then
            # an earlier copy of our rules without the managed-block markers
            sudo install -m 0644 "$SRC/extras/apparmor/wg-quick-cyberghost" "$AA_LOCAL"
        else
            sudo tee -a "$AA_LOCAL" < "$SRC/extras/apparmor/wg-quick-cyberghost" >/dev/null
            sudo chmod 0644 "$AA_LOCAL"
        fi
        sudo apparmor_parser -r "$AA_PROFILE"
    fi
fi

echo
echo "Done. Start it from the app grid (search \"ghostbar\"), or run:  gtk-launch ghostbar"
echo "(Enable 'Start at login' from the tray menu's Settings.)"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "Note: add ~/.local/bin to your PATH.";; esac
