#!/usr/bin/env bash
# Baut das Flatpak aus diesem Quellstand und installiert es für den eigenen Benutzer.
#   flatpak/bauen.sh            bauen und installieren (auch zum Aktualisieren nach git pull)
#   flatpak/bauen.sh --bundle   zusätzlich collagen.flatpak zum Weitergeben erzeugen
# Voraussetzung (einmalig):  sudo apt install flatpak flatpak-builder
set -euo pipefail
DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
ID=io.github.mohnstollen.Collagen
cd "$DIR"
for cmd in flatpak flatpak-builder; do
  if ! command -v "$cmd" >/dev/null; then
    echo "Fehler: Bitte zuerst installieren:  sudo apt install flatpak flatpak-builder" >&2
    exit 1
  fi
done
flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
# beim ersten Mal lädt das KDE-Laufzeit und -SDK (≈ 1,5 GB), danach nur Änderungen
flatpak-builder --user --install --force-clean --install-deps-from=flathub \
  --repo="$DIR/repo" "$DIR/build" "$DIR/$ID.yml"
if [ "${1:-}" = "--bundle" ]; then
  flatpak build-bundle --runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo \
    "$DIR/repo" "$DIR/collagen.flatpak" "$ID"
  echo "Erzeugt: $DIR/collagen.flatpak"
fi
echo "Collagen ist installiert: im Anwendungsmenü oder mit  flatpak run $ID"
