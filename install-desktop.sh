#!/usr/bin/env bash
# Trägt Collagen ins Anwendungsmenü und in "Öffnen mit" (gThumb, Thunar …) ein.
#   ./install-desktop.sh            eintragen
#   ./install-desktop.sh --remove   wieder entfernen
set -euo pipefail
DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
FILE="$APPS/collagen.desktop"

if [ "${1:-}" = "--remove" ]; then
  rm -f "$FILE"
  command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" || true
  echo "Collagen wurde aus dem Menü entfernt."
  exit 0
fi

chmod +x "$DIR/collagen.sh"
mkdir -p "$APPS"
cat > "$FILE" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Collagen
GenericName=Foto-Collage
Comment=Druckfertige Foto-Collagen für Kalender
Exec="$DIR/collagen.sh" %F
Icon=$DIR/src/collagen/data/collagen.svg
Terminal=false
Categories=Graphics;Photography;
MimeType=image/jpeg;image/png;image/webp;image/tiff;image/heic;image/heif;inode/directory;
StartupWMClass=collagen
DESKTOP
command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" || true
echo "Collagen ist jetzt im Menü (Grafik) und unter „Öffnen mit“ eingetragen."
