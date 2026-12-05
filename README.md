# Collagen

Druckfertige Foto-Collagen für Kalender – eine Linux-Desktop-App (Python + Qt).
Die fertige Collage wird als **ein Bild** in den Kalender-Editor eingesetzt (z. B. Lidl Fotos).

- Läuft komplett offline, keine Konten, keine Telemetrie
- Originalfotos werden nie verändert; Projekte verweisen nur auf die Dateien
- Anforderungen und Entscheidungen: [`docs/anforderungen.md`](docs/anforderungen.md)

## Installation (MX Linux / Debian)

Einmalig die Systempakete installieren:

```bash
sudo apt install git python3-venv libxcb-cursor0
```

Programm herunterladen:

```bash
git clone https://github.com/mohnstollen/collagen.git ~/collagen
```

Starten (beim ersten Start wird automatisch eine Python-Umgebung eingerichtet, das dauert 1–2 Minuten):

```bash
~/collagen/collagen.sh
```

Ins Anwendungsmenü und in „Öffnen mit“ (gThumb, Thunar) eintragen:

```bash
~/collagen/install-desktop.sh
```

Aktualisieren auf den neuesten Stand:

```bash
git -C ~/collagen pull
```

## Arbeitsweise

### Weg A: Fotos selbst aussuchen (empfohlen)

1. Fotos in **gThumb** ansehen und die passenden in einen Ordner kopieren, z. B. `~/Bilder/Collage_Januar/`.
2. Den Ordner an Collagen übergeben – eine der Möglichkeiten:
   - Ordner aus dem Dateimanager ins Collagen-Fenster ziehen
   - **Datei → Ordner öffnen …** (Strg+O)
   - im Terminal: `~/collagen/collagen.sh ~/Bilder/Collage_Januar`
3. Collagen verwendet **alle** Fotos aus dem Ordner und schlägt sofort ein Layout vor.
4. Kommen später Fotos in den Ordner dazu (oder werden gelöscht), erscheint oben ein Hinweis
   „Collage aktualisieren“. Zoom und Ausschnitte bleiben dabei erhalten.

Ohne Kopieren: Fotos in gThumb markieren → Rechtsklick → **Öffnen mit → Collagen**
(nach `install-desktop.sh`).

### Bedienung

| Aktion | So geht's |
|---|---|
| Ausschnitt verschieben | Foto in der Collage mit der Maus ziehen |
| Zoomen im Feld | Mausrad über dem Foto |
| Ausschnitt zurücksetzen | Doppelklick auf das Foto (oder Taste `0`) |
| Zwei Fotos tauschen | **Strg** gedrückt halten und Foto auf ein anderes Feld ziehen |
| Foto ersetzen | Foto aus dem Fotopool (links) auf ein Feld ziehen |
| Foto verwenden / nicht verwenden | Doppelklick im Fotopool |
| Hauptbild (größtes Feld) | Rechtsklick → „Als Hauptbild markieren“ oder Taste `H` |
| Andere Layout-Vorschläge | **Neu würfeln** (Taste `R`) oder Vorschlag rechts anklicken |
| Rückgängig / Wiederholen | Strg+Z / Strg+Umschalt+Z |
| Exportieren | Strg+E |
| Projekt speichern | Strg+S (Datei `*.collagen`) |

### Ampel (Auflösung)

Jedes Foto bekommt einen Punkt: **grün** ab 200 dpi, **gelb** ab 120 dpi, **rot** darunter
(einstellbar). Der Lidl-Editor sieht immer ein 300-dpi-Bild und warnt deshalb nie – die Ampel
in Collagen ist die einzige Stelle, an der ein zu stark vergrößertes Foto auffällt.

### Qualitätshinweise im Fotopool

Collagen analysiert die Fotos im Hintergrund:

- ⚠ **unscharf**, **zu dunkel**, **überbelichtet**
- farbiger Streifen = **Serie** (ähnliche Fotos / Dubletten), ★ = bestes Foto der Serie
- „Serien zusammenfassen“ blendet die schwächeren Fotos einer Serie aus
- Sortierung „Qualität (beste zuerst)“
- **Bearbeiten → Serien: nur das beste Foto verwenden** bzw. **Unscharfe und fehlbelichtete
  Fotos nicht verwenden** – die Fotos bleiben im Pool, es wird nichts gelöscht

### Formate (Profile)

Vorbelegt ist *Lidl Fotos – Wandkalender A3 hoch* (305,49 × 316,24 mm, 300 dpi → 3608 × 3735 px)
mit den Sperrzonen für Spiralbindung (oben 10 mm) und Aufhängeloch (oben mittig).
Die Sperrzonen sind aus einem Editor-Screenshot geschätzt. Wer sie anpassen will:
**Profile verwalten … → Duplizieren** und die Werte ändern.

Eigene Profile liegen in `~/.config/collagen/profiles/` und lassen sich im- und exportieren.

## Kommandozeile

```bash
~/collagen/collagen.sh render ~/Bilder/Collage_Januar -o ~/Bilder/Januar.jpg --layout mosaic --gap 4
```

`--help` zeigt alle Optionen (Layout, Variante, Abstand, Rand, Rahmen, Hintergrund, Profil).

## Entwicklung

```bash
cd ~/collagen && ./collagen.sh render --help   # richtet .venv ein
.venv/bin/pip install pytest
.venv/bin/python -m pytest
```

Aufbau:

- `src/collagen/core/` – ohne Oberfläche: Profile, Fotoladen mit Farbmanagement (Display P3 → sRGB),
  Layout-Engine, Rendering und Export, Projektdatei, Qualitätsanalyse
- `src/collagen/gui/` – PySide6-Oberfläche
- Zwischenspeicher: `~/.cache/collagen/` (Vorschaubilder, Analysewerte; kann jederzeit gelöscht werden)
