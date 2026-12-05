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
2. Den Ordner in Collagen öffnen – eine der Möglichkeiten:
   - Ordner aus dem Dateimanager ins Collagen-Fenster ziehen
   - **Datei → Ordner öffnen …** (Strg+O)
   - im Terminal: `~/collagen/collagen.sh ~/Bilder/Collage_Januar`
3. Die Fotos erscheinen im **Fotopool** (links). Ziehe die gewünschten Fotos auf die Collage –
   einzeln oder mehrere markiert (Strg/Umschalt + Klick). Collagen ordnet sie automatisch an.
   „Alle in die Collage“ übernimmt alle auf einmal.
4. Ungeeignete Fotos nimmst du mit dem **×** (erscheint beim Überfahren eines Fotos) wieder heraus.
   Sie bleiben im Fotopool.
5. Kommen später Fotos in den Ordner dazu, erscheinen sie automatisch im Fotopool.

Ohne Kopieren: Fotos in gThumb markieren → Rechtsklick → **Öffnen mit → Collagen**
(nach `install-desktop.sh`). So übergebene Fotos kommen direkt in die Collage.

### Kalender (13 Seiten)

**Datei → Neuer Kalender …** (Strg+Umschalt+N) legt einen Kalender mit Deckblatt und Januar bis
Dezember an. Format, Gestaltung und Ampel gelten für alle Seiten; die Layout-Art wählst du pro Seite.

Am einfachsten mit einem Hauptordner und einem Unterordner pro Seite:

```
Kalender_2027/
├── 00_Deckblatt/
├── 01_Januar/
├── 02_Februar/
└── …
```

Erkannt werden auch Namen wie `Januar`, `1 Jan`, `2027-03` oder `Titel`. Alternativ sortiert
Collagen alle Fotos eines Ordners **nach Aufnahmedatum** in die Monate (optional nur ein Jahr).
Ohne Ordner entsteht ein leerer Kalender; **Datei → Ordner öffnen …** weist dann der gerade
gezeigten Seite einen Ordner zu.

- **Seitenleiste** über der Collage: Seite anklicken oder Strg+Bild auf / Strg+Bild ab.
  Punkt = Ampel der Seite, ⚠ = Foto kommt auf mehreren Seiten vor.
- Fotos aus dem Fotopool auf eine andere Seite in der Leiste ziehen: dort zusätzlich verwenden.
- **Gesamtvorschau** (Strg+G): alle Seiten nebeneinander, Doppelklick öffnet eine Seite.
- **Kalender exportieren …** (Strg+Umschalt+E): alle Seiten mit Fotos als `00_Deckblatt.jpg`,
  `01_Januar.jpg` … in einen Ordner. „Exportieren …“ exportiert nur die aktuelle Seite.
- „Doppelte Fotos melden“ lässt sich in der Gruppe *Kalender* abschalten.

### Bedienung

| Aktion | So geht's |
|---|---|
| Ausschnitt verschieben | Foto in der Collage mit der Maus ziehen |
| Zoomen im Feld | Mausrad über dem Foto |
| Ausschnitt zurücksetzen | Doppelklick auf das Foto (oder Taste `0`) |
| Zwei Fotos tauschen | **Strg** gedrückt halten und Foto auf ein anderes Feld ziehen |
| Fotos hinzufügen | aus dem Fotopool auf die Collage ziehen (auch mehrere markierte) |
| Foto ersetzen | mit **Strg** aus dem Fotopool auf ein Foto der Collage ziehen |
| Foto aus der Collage nehmen | **×** auf dem Foto, Taste Entf, oder mit Strg zurück in den Fotopool ziehen |
| In die Collage / heraus | Doppelklick im Fotopool |
| Hauptbild (größtes Feld) | Rechtsklick → „Als Hauptbild markieren“ oder Taste `H` |
| Feld sperren (bleibt beim Neu-Anordnen stehen) | Rechtsklick → „Feld sperren“ oder Taste `L`; 🔒 im Feld. *Bearbeiten → Alle Sperren aufheben* |
| Polaroid beschriften | Doppelklick auf den weißen Rand unten (oder Rechtsklick → „Beschriftung …“) |
| Druckgröße prüfen | Strg+1 = 100 % (echte Größe auf dem Bildschirm), Strg+0 = ganze Seite, Strg+Mausrad zoomen, mittlere Maustaste verschieben |
| Andere Layout-Vorschläge | **Neu würfeln** (Taste `R`) oder Vorschlag rechts anklicken |
| Rückgängig / Wiederholen | Strg+Z / Strg+Umschalt+Z |
| Exportieren | Strg+E |
| Projekt speichern | Strg+S (Datei `*.collagen`); ungespeicherte Änderungen werden jede Minute gesichert und nach einem Absturz beim nächsten Start angeboten |

### Layout-Arten

Rechts unter **Layout → Art**:

| Art | Was passiert |
|---|---|
| Automatisch | probiert Raster, Mosaik und Hauptbild und schlägt die besten vor |
| Raster / Mosaik / Hauptbild | gleichmäßiges Gitter, Zeilen mit gleicher Höhe, ein großes Foto mit kleinen daneben |
| **Nebeneinander** | alle Fotos in einer Reihe oder Spalte (oder zwei Reihen), gut für Panoramas |
| **Kreuz und quer** | Fotos leicht gedreht und überlappend verteilt; **Drehung bis** legt den Winkel fest |
| **Polaroid** | weiße Karten mit breitem unteren Rand, als „gestreut“ oder „geordnet“ |
| **Form** | Fotos füllen ein **Herz**, einen **Kreis**, einen **Stern** oder einen **Text** (z. B. „2027“) |

Bei *Kreuz und quer* und *Polaroid* ist **Schatten** (unter Gestaltung) automatisch an. Jedes
**Neu würfeln** ergibt eine neue Streuung. Bei *Form* bleibt der Hintergrund außerhalb der Form
frei – eine Hintergrundfarbe unter Gestaltung lässt die Form gut hervortreten.

### Smart Crop (Gesichter)

Collagen erkennt Gesichter beim Analysieren der Fotos (lokal, ohne Internet) und
- wählt den Bildausschnitt so, dass Gesichter samt Haaren und Kinn im Feld bleiben,
- bevorzugt Layouts, in denen Gruppenfotos ein passendes Feld bekommen statt Köpfe abzuschneiden.

Ein von Hand verschobener oder gezoomter Ausschnitt hat immer Vorrang; **Doppelklick** bzw.
Taste `0` setzt ihn wieder auf den automatischen Ausschnitt zurück. Abschalten lässt sich das
unter *Gestaltung → Gesichter im Bild halten (Smart Crop)*.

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
Hat ein Profil eine **maximale Dateigröße**, senkt der Export die JPEG-Qualität (bis 70), bis die
Datei passt, und vermerkt das im Exportbericht.

## Kommandozeile

```bash
~/collagen/collagen.sh render ~/Bilder/Collage_Januar -o ~/Bilder/Januar.jpg --layout mosaic --gap 4
~/collagen/collagen.sh render ~/Bilder/Collage_Februar -o ~/Bilder/Februar.jpg --layout shape --shape heart --background '#f3e6e6'
~/collagen/collagen.sh render ~/Bilder/Collage_März -o ~/Bilder/März.jpg --layout polaroid --angle 8
```

`--help` zeigt alle Optionen (Layout, Variante, Form, Text, Drehung, Schatten, Abstand, Rand, Rahmen, Hintergrund, Profil).

Ganzer Kalender ohne Oberfläche (aus Unterordnern, nach Datum oder aus einem gespeicherten Kalenderprojekt):

```bash
~/collagen/collagen.sh kalender ~/Bilder/Kalender_2027 -o ~/Bilder/Kalender_2027/Export
```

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
