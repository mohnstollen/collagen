#!/bin/sh
# Startet Collagen im Flatpak. Einstellungen, Profile und Caches liegen wie
# ohne Flatpak in ~/.config/collagen, ~/.cache/collagen und ~/.local/state/collagen
# (freigegeben in finish-args), nicht unter ~/.var/app.
export XDG_CONFIG_HOME="$HOME/.config"
export XDG_CACHE_HOME="$HOME/.cache"
export XDG_STATE_HOME="$HOME/.local/state"
exec python3 -m collagen "$@"
