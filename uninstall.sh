#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Sean Duffy
set -euo pipefail
pkill -f "python3 -m ghostbar" 2>/dev/null || true
rm -rf "$HOME/.local/share/ghostbar" "$HOME/.local/bin/ghostbar" \
       "$HOME/.local/share/applications/ghostbar.desktop" "$HOME/.config/autostart/ghostbar.desktop"
sudo rm -f /usr/local/libexec/ghostbar-helper /etc/sudoers.d/ghostbar
echo "Removed ghostbar. Your favorites/recents remain in ~/.config/ghostbar (delete it to reset)."
