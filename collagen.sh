#!/usr/bin/env bash
# Startet Collagen. Beim ersten Start wird eine Python-Umgebung eingerichtet (.venv).
#   ./collagen.sh                 Programm starten
#   ./collagen.sh ORDNER          Ordner mit Fotos öffnen
#   ./collagen.sh projekt.collagen
#   ./collagen.sh render ORDNER -o januar.jpg   Collage ohne Oberfläche erzeugen
#   ./collagen.sh archiv analysieren /mnt/nas/Fotos 2026   Fotoarchiv analysieren
set -euo pipefail
DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
VENV="$DIR/.venv"
STAMP="$VENV/.installiert-$(sha1sum "$DIR/pyproject.toml" | cut -c1-12)"

if [ ! -x "$VENV/bin/python" ]; then
  echo "Richte die Python-Umgebung ein (einmalig, dauert 1–2 Minuten) …"
  if ! python3 -m venv "$VENV"; then
    echo "Fehler: Bitte zuerst installieren:  sudo apt install python3-venv" >&2
    exit 1
  fi
fi
if [ ! -f "$STAMP" ]; then
  "$VENV/bin/python" -m pip install --quiet --upgrade pip
  # mit Suche im Fotoarchiv; gibt es deren Pakete für diese Python-Version nicht, ohne sie
  if ! "$VENV/bin/python" -m pip install --quiet -e "$DIR[suche]" 2>/dev/null; then
    "$VENV/bin/python" -m pip install --quiet -e "$DIR"
  fi
  rm -f "$VENV"/.installiert-*
  touch "$STAMP"
fi
if [ "${1:-}" != "render" ] && command -v /sbin/ldconfig >/dev/null && ! /sbin/ldconfig -p | grep -q "libxcb-cursor.so.0"; then
  echo "Hinweis: Falls das Fenster nicht startet:  sudo apt install libxcb-cursor0" >&2
fi
exec "$VENV/bin/python" -m collagen "$@"
