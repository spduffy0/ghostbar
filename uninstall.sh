#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Sean Duffy
set -euo pipefail
pkill -f "^/usr/bin/python3 -m ghostbar$" 2>/dev/null || true
rm -rf "$HOME/.local/share/ghostbar" "$HOME/.local/bin/ghostbar" \
       "$HOME/.local/share/applications/ghostbar.desktop" "$HOME/.config/autostart/ghostbar.desktop"
sudo rm -f /usr/local/libexec/ghostbar-helper /etc/sudoers.d/ghostbar
AA_LOCAL=/etc/apparmor.d/local/wg-quick
if sudo grep -q ">>> ghostbar" "$AA_LOCAL" 2>/dev/null; then
    sudo sed -i '/^# >>> ghostbar/,/^# <<< ghostbar/d' "$AA_LOCAL"
    # remove the file if only whitespace is left
    if ! sudo grep -q '[^[:space:]]' "$AA_LOCAL"; then sudo rm -f "$AA_LOCAL"; fi
    sudo apparmor_parser -r /etc/apparmor.d/wg-quick 2>/dev/null || true
fi
echo "Removed ghostbar. Your favorites/recents remain in ~/.config/ghostbar (delete it to reset)."
