# Collagen

Druckfertige Foto-Collagen für Kalender – eine Linux-Desktop-App (Python + Qt).
Die fertige Collage wird als **ein Bild** in den Kalender-Editor eingesetzt (z. B. Lidl Fotos).

- Läuft komplett offline, keine Konten, keine Telemetrie
- Originalfotos werden nie verändert; Projekte verweisen nur auf die Dateien
- Anforderungen und Entscheidungen: [`docs/anforderungen.md`](docs/anforderungen.md)

## Installation als Flatpak (MX Linux / Debian)

Einmalig die Systempakete installieren und das Programm herunterladen:

```bash
sudo apt install git flatpak flatpak-builder
```

```bash
git clone https://github.com/mohnstollen/collagen.git ~/collagen
```

Flatpak bauen und installieren (beim ersten Mal werden ≈ 1,5 GB KDE-Laufzeit und -SDK von
Flathub geladen, das Bauen dauert dann ein paar Minuten):

```bash
~/collagen/flatpak/bauen.sh
```

Danach steht Collagen im Anwendungsmenü (Grafik) und unter „Öffnen mit“. Aktualisieren:

```bash
git -C ~/collagen pull && ~/collagen/flatpak/bauen.sh
```

Im Terminal heißt der Befehl `flatpak run io.github.mohnstollen.Collagen` statt
`~/collagen/collagen.sh`, z. B. `flatpak run io.github.mohnstollen.Collagen render ORDNER -o januar.jpg`.
Einstellungen, eigene Profile und Caches teilt das Flatpak mit der Installation ohne Flatpak
(`~/.config/collagen`, `~/.cache/collagen`). Das Flatpak darf das Home-Verzeichnis, `/mnt`,
`/media` und vom Dateimanager eingehängte Netzlaufwerke lesen und schreiben.
`flatpak/bauen.sh --bundle` erzeugt zusätzlich eine Datei `collagen.flatpak` für andere Rechner.
Wenn du das Flatpak nutzt, trage `install-desktop.sh` nicht zusätzlich ein, sonst erscheint
Collagen zweimal im Menü (`~/collagen/install-desktop.sh --remove` nimmt den alten Eintrag heraus).

## Installation ohne Flatpak (MX Linux / Debian)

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
   „Alle in die Collage“ übernimmt alle auf einmal (ab 25 Fotos fragt Collagen nach, weil die
   Fotos sonst nur wenige Zentimeter groß werden). **Auswählen …** (Strg+Umschalt+A) wählt
   automatisch die besten N Fotos: je Serie das beste, ohne unscharfe, über die Aufnahmezeit verteilt.
4. Ungeeignete Fotos nimmst du mit dem **×** (erscheint beim Überfahren eines Fotos) wieder heraus.
   Sie bleiben im Fotopool.
5. Kommen später Fotos in den Ordner dazu, erscheinen sie automatisch im Fotopool.
6. **Fotos aus mehreren Ordnern mischen:** **Datei → Weiteren Ordner hinzufügen …**
   (Strg+Umschalt+I) oder einen weiteren Ordner ins Fenster ziehen. Die Fotos kommen zusätzlich
   in den Fotopool, die Collage bleibt unverändert. Öffnest du mit „Ordner öffnen“ einen Ordner,
   obwohl schon Fotos da sind, fragt Collagen: **Hinzufügen** oder **Neu beginnen**.
   Alle Ordner werden beobachtet und im Projekt gespeichert.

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
Die dritte Möglichkeit ist ein **gemeinsamer Fotopool**: Alle Fotos eines Ordners stehen auf
jeder Seite zur Auswahl, und du ziehst pro Monat die passenden in die Collage. Fotos, die schon
auf einer anderen Seite verwendet werden, tragen im Fotopool ein blaues Kalender-Zeichen und
„auch: Jan, Mär“.

Ohne Ordner entsteht ein leerer Kalender. **Datei → Ordner öffnen …** fragt dann, ob der Ordner
**für alle Seiten** (gemeinsamer Fotopool) oder **nur für die gezeigte Seite** gelten soll.
Hat die Seite schon Fotos, wird der Ordner auf Wunsch **hinzugefügt** – platzierte Fotos bleiben.
Mehrere gemeinsame Ordner ergänzen sich.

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
| Zwei Fotos tauschen (Layout bleibt) | **⇄**-Knopf auf dem Foto (erscheint beim Überfahren) auf ein anderes Foto ziehen, oder **Strg**+Ziehen, oder Rechtsklick → „Mit anderem Feld tauschen …“ und dann das Ziel anklicken |
| Foto in seiner Reihe verschieben (Box behält ihre Größe) | **⇄**-Knopf oder **Strg**+Ziehen auf ein Foto derselben Reihe oder Spalte: eine grüne Linie zeigt, ob es davor oder dahinter landet, die übrigen Boxen rücken nach. Mit **Umschalt** wird stattdessen getauscht |
| Zuschneiden | Rechtsklick → **„Zuschneiden …“** (Taste `Z`): Rahmen über dem ganzen Foto verschieben, an den Ecken ziehen oder neu aufziehen. Mit **„Seitenverhältnis des Feldes beibehalten“** passt das Foto genau in sein Feld, der Rest der Collage bleibt; ohne Häkchen ist jede Form möglich und die Collage wird neu angeordnet (Strg+Z: zurück). Das Original bleibt unverändert; Rechtsklick → „Zuschnitt aufheben“ zeigt wieder das ganze Foto |
| Foto durch ein ähnliches ersetzen | Rechtsklick → „Ersetzen durch ähnliches Foto …“ (andere Fotos derselben Serie oder vom selben Moment aus dem Fotopool): ein Fenster zeigt sie groß nebeneinander, darüber das jetzige zum Vergleich; Größe per Regler oder Strg+Mausrad, Leertaste = Großansicht, Doppelklick/Enter = einsetzen |
| Fotos frei anordnen | **Freiform** (Taste `F`): Foto ziehen = verschieben, Ecken = Größe (Umschalt: Seitenverhältnis frei), Punkt oben = drehen (rastet bei 0°/15°-Schritten ein, Umschalt: frei). So bearbeitete Fotos behalten ihren Platz beim Neu-Würfeln |
| Nach vorne / hinten | Rechtsklick → „Ganz nach vorne / hinten“ (Strg+] / Strg+[) |
| Fotos hinzufügen | aus dem Fotopool auf die Collage ziehen (auch mehrere markierte) |
| Foto ersetzen | mit **Strg** aus dem Fotopool auf ein Foto der Collage ziehen |
| Foto aus der Collage nehmen | **×** auf dem Foto, Taste Entf, oder mit Strg zurück in den Fotopool ziehen |
| In die Collage / heraus | Doppelklick im Fotopool |
| Fotos größer sehen | Regler **Größe** über dem Fotopool (oder Strg+Mausrad im Pool), dazu die Pool-Leiste breiter ziehen |
| Großansicht | Foto im Pool anklicken, **Leertaste** (oder Rechtsklick → „Groß anzeigen“): Pfeiltasten oder Mausrad blättern, Enter = in die Collage / heraus, **Strg+Enter** = statt des in der Collage markierten Fotos einsetzen (z. B. wenn jemand die Augen zu hat), Leertaste/Esc schließt. In „Beste Fotos“ genauso: Enter = in den Fotopool, F = Favorit |
| Fotopool aufräumen | **Bearbeiten → Unbenutzte Fotos aus dem Pool entfernen …** oder Rechtsklick in den Fotopool: alle Fotos, die nicht in der Collage sind, verschwinden aus dem Pool (im Kalender: nur diese Seite oder alle Seiten). Die Dateien bleiben, wo sie sind; ein beobachteter Ordner holt sie nicht zurück, neue Fotos kommen weiter dazu. Strg+Z macht es rückgängig |
| Hauptbild (größtes Feld) | Rechtsklick → „Als Hauptbild markieren“ oder Taste `H` |
| Feld sperren (bleibt beim Neu-Anordnen stehen) | Rechtsklick → „Feld sperren“ oder Taste `L`; 🔒 im Feld. *Bearbeiten → Alle Sperren aufheben* |
| Polaroid beschriften | Doppelklick auf den weißen Rand unten (oder Rechtsklick → „Beschriftung …“) |
| Druckgröße prüfen | Strg+1 = 100 % (echte Größe auf dem Bildschirm), Strg+0 = ganze Seite, Strg+Mausrad zoomen, mittlere Maustaste verschieben |
| Andere Layout-Vorschläge | **Neu würfeln** (Taste `R`) oder Vorschlag rechts anklicken |
| Rückgängig / Wiederholen | Strg+Z / Strg+Umschalt+Z |
| Exportieren | Strg+E |
| Druckprobe | **Datei → Druckprobe** (Strg+P): PDF mit einem A4-Ausschnitt in Originalgröße um das gewählte Foto, mit 50-mm-Messbalken. Mit „Tatsächlicher Größe“ drucken |
| Hell / Dunkel | **Ansicht → Design**: wie das System, Hell oder Dunkel |
| Projekt speichern | Strg+S (Datei `*.collagen`); ungespeicherte Änderungen werden jede Minute gesichert und nach einem Absturz beim nächsten Start angeboten. Die Datei enthält nur Verweise auf die Fotos, keine Kopien |
| Projekt öffnen | Strg+Umschalt+O; ein Fortschrittsfenster zeigt, wie viele Fotos schon gelesen sind („Abbrechen“ lässt das bisherige Projekt offen) |

### Layout-Arten

Rechts unter **Layout → Art**:

| Art | Was passiert |
|---|---|
| Automatisch | probiert Raster, Mosaik und Hauptbild und schlägt die besten vor |
| Raster / Mosaik / Hauptbild | gleichmäßiges Gitter, Zeilen mit gleicher Höhe, ein großes Foto mit kleinen daneben |
| **Nebeneinander** | alle Fotos in einer Reihe oder Spalte (oder zwei Reihen), gut für Panoramas |
| **Kreuz und quer** | Fotos leicht gedreht und überlappend verteilt; **Drehung bis** legt den Winkel fest |
| **Polaroid** | weiße Karten mit breitem unteren Rand, als „gestreut“ oder „geordnet“ |
| **Form** | Fotos füllen ein **Herz**, einen **Kreis**, einen **Stern**, einen **Text** (z. B. „2027“) oder eine **eigene Form** aus einer SVG- oder PNG-Datei (transparenter Hintergrund oder dunkle Form auf hellem Grund) |

Bei *Kreuz und quer* und *Polaroid* ist **Schatten** (unter Gestaltung) automatisch an. Jedes
**Neu würfeln** ergibt eine neue Streuung. Bei *Form* bleibt der Hintergrund außerhalb der Form
frei – eine Hintergrundfarbe unter Gestaltung lässt die Form gut hervortreten.

Unter *Gestaltung → Deko* gibt es **Klebeband**, **Pinnnadeln** oder beides gemischt. Position,
Winkel und Farbe variieren pro Foto, bleiben aber beim erneuten Öffnen gleich (nicht bei Formen).

### Filter und Bildkorrektur

Unter **Bildkorrektur (alle Fotos)** rechts gibt es einen einheitlichen **Filter** (Schwarz-Weiß,
Sepia, Vintage, Sommer/warm, Winter/kühl, Matt) mit einstellbarer Stärke, eine
**Auto-Korrektur** (Tonwert und Weißabgleich) und Regler für **Helligkeit, Kontrast, Sättigung
und Wärme**. Das gilt für alle Fotos der Collage – im Kalender für alle Seiten – und sorgt dafür,
dass Fotos aus verschiedenen Kameras zusammenpassen.

Einzelne Fotos: Rechtsklick → **Foto korrigieren …** (Taste `K`) mit Vorher/Nachher-Vorschau.
Die Werte kommen zur gemeinsamen Korrektur hinzu; ein Filter dort ersetzt den gemeinsamen Filter
für dieses Foto. Die Originaldateien bleiben unverändert.

### Stilvorlagen und Farben

**Gestaltung → Vorlage** wendet eine komplette Gestaltung auf einmal an (Abstände, Rahmen,
Schatten, Deko, Hintergrund, Filter) – im Kalender auf alle Seiten. Mitgeliefert sind *Klassisch
weiß*, *Galerie mit Rahmen*, *Pinnwand*, *Vintage-Album*, *Schwarz-Weiß elegant*, *Sommer* und
*Winter*. **Speichern …** legt die aktuelle Gestaltung als eigene Vorlage ab
(`~/.config/collagen/stile/`).

**Farben aus den Fotos …** schlägt Hintergrundfarben, einen Verlauf in der Akzentfarbe und
Rahmenfarben vor, die aus den Fotos der Collage berechnet werden; im Kalender zusätzlich Farben
der Jahreszeit für den gezeigten Monat.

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

### Fotoarchiv auf dem NAS (beste Fotos pro Ordner)

Für große Sammlungen (zehntausende Fotos) analysiert ein Docker-Container auf dem NAS alle
Fotos im Hintergrund: beim ersten Mal alle, danach nur neue, geänderte und verschobene.
Ergebnisse und Vorschaubilder liegen im versteckten Ordner `.collagen` der Foto-Freigabe;
die Fotos selbst werden nie verändert. Einrichtung: [nas/ANLEITUNG.md](nas/ANLEITUNG.md).

- **Reiter „Beste Fotos“** in der linken Leiste, neben dem Fotopool (Strg+B wechselt hin und
  her): oben Jahr → Monat → Ordner (neueste oben, mit Suche), darunter die besten und
  abwechslungsreichsten Fotos. **Direkt auf die Collage ziehen** – kein zweites Fenster mehr
  davor; Doppelklick, Enter oder „In den Pool“ legt sie in den Fotopool (beim Ziehen über den
  Reiter „Fotopool“ öffnet er sich). Fotos, die schon in einer Collage stecken, tragen ein ✓
  (im Tooltip: auf welchen Kalenderseiten)
- **Platz auf kleinen Bildschirmen** (1366 × 768): Der Ordnerbaum klappt ein, sobald ein Ordner
  per Doppelklick oder Enter gewählt ist (der Knopf darüber zeigt ihn und klappt ihn wieder
  auf); die Filter liegen hinter „Filter ▸“, daneben steht, welche gerade gelten; die
  Vorschaugröße ist einstellbar (Regler bei den Filtern, Strg+Mausrad). **Alle Fotos** eines
  Ordners: „Beste zeigen“ über 500 hinaus hochzählen oder „alle“ eintippen (für wirklich alle
  zusätzlich „Screenshots & Co.“ und „Ausgeblendete“ ankreuzen); die Einstellung bleibt. **F9** blendet die
  rechte Leiste „Einstellungen“ aus und ein – beim Aussuchen bekommt die Collage so die ganze
  Breite. Leistenbreiten und die ausgeblendete Leiste merkt sich Collagen
- **Monat oder Jahr** anklicken: die besten Fotos aus allen Ordnern zusammen, über die Tage
  verteilt (nicht zehn Fotos von derselben Radtour) – passend zu den Kalenderseiten. Der Monat
  kommt aus dem Ordnernamen (`26-10-24 …`) oder dem Aufnahmedatum
- **Suche im Bild:** oben eingeben, was auf den Fotos zu sehen ist – „Kuchen“, „Hund im Schnee“,
  „Sonnenuntergang am See“ (Deutsch, Englisch und viele andere Sprachen), im gewählten Ordner,
  Monat oder Jahr; die passendsten Fotos zuerst, „Treffer: weit / normal / eng“ regelt, wie
  sicher ein Foto passen muss, die Filter darunter gelten weiter. Spitznamen und seltene Wörter
  kennt das Modell kaum – dann beschreiben („Trabant Auto“ oder „altes DDR-Auto“ statt „Trabi“).
  Beim ersten Mal lädt Collagen das Sprachmodell (139 MB, einmalig); gesucht wird lokal auf
  dem Laptop, nichts geht ins Internet. Bei „Normal“ und „Eng“ muss ein Foto fast so gut passen
  wie die besten Treffer – „Mercedes“ zwischen lauter Autos liefert nicht mehr jedes Auto
- **Suche nach Ort:** ein Ortsname im Suchfeld sucht nach dem Aufnahmeort (aus den GPS-Daten
  der Fotos): „Dresden“ (mit allen Stadtteilen), „Blasewitz“, „Landkreis Meißen“, „Sachsen“,
  „Italien“ – auch zusammen mit einer Bildsuche: „Kuchen in Dresden“. Das Ortsverzeichnis
  (GeoNames) ist eingebaut, es geht nichts ins Internet. In Anführungszeichen („"Essen"“) wird
  nur im Bild gesucht, nicht nach der Stadt. Der Aufnahmeort steht auch im Tooltip jedes Fotos
- **Groß anzeigen** (Leertaste): das Foto in der Vorschaugröße vom NAS (1600 px), Pfeiltasten
  blättern, Enter legt es in den Fotopool, F macht es zum Favoriten
- **Ähnliche suchen** (S): ein oder mehrere Fotos auswählen – Collagen sucht Fotos, auf denen
  Ähnliches zu sehen ist; ideal für Dinge, die das Sprachmodell nicht kennt („alle Trabis im
  Mai“: einen Trabi auswählen, dann links den Monat oder das Jahr anklicken). Braucht kein
  Sprachmodell; ein Suchtext dazu („Trabant“) verbessert die Treffer, mehrere Beispielfotos auch.
  ✕ neben „Ähnlich wie …“ beendet die Suche
- **Filter:** „Beste zeigen“ (Anzahl), **KI-Note ab** (1–10, über alle Ordner vergleichbar),
  Kategorie, **Gesichter** (mit, ohne, Porträt, Gruppe ab 3), Screenshots & Co.,
  Ausgeblendete und **Format** (alle, nur Hochformat, nur Querformat – Taste `O` schaltet um);
  darüber steht, wie viele Fotos passen
- Unter jedem Foto stehen KI-Note und Kategorie (⚠ bei Screenshot, Display …); Ordner, die noch
  nicht mit KI bewertet sind, erscheinen grau
- **★ Favorit** (F) steht immer vorne, **Ausblenden** (H) wird nicht mehr vorgeschlagen –
  gespeichert neben dem Archiv, gilt also auf jedem Rechner
- Wird ein Ordner aus der Freigabe geöffnet, übernimmt Collagen Bewertung, Gesichter und
  Vorschaubilder vom NAS: kein Warten auf die Analyse, kaum Datenverkehr über das WLAN
- **KI-Bewertung** auf dem NAS (CLIP, lokal): Ästhetik-Note 1–10, Kategorie (Landschaft,
  Menschen, Essen …), Erkennen derselben Szene aus anderem Blickwinkel; Screenshots,
  Dokumente, Kassenzettel und Fotos von Displays wandern nach hinten. Die Bewertung fließt
  auch in „Automatisch auswählen“ und die Qualitätshinweise im Fotopool ein
- Den Stand des NAS holt Collagen als Kopie auf den Laptop (`~/.cache/collagen/archiv/`). Einen
  neueren Stand kopiert es im Hintergrund, bis dahin gilt der vorige – das Programm wartet nie auf
  das Netzwerk. Wer das Archiv einmal ganz abschalten will: `COLLAGEN_KEIN_ARCHIV=1 ~/collagen/collagen.sh`

### Wenn das Fenster nicht mehr reagiert

Steht Collagen länger als 5 Sekunden still, notiert es die Stelle im Programm in
`~/.cache/collagen/haenger.log` (und eine Zeile im Terminal). Diese Datei hilft bei der Fehlersuche.
Die Terminalmeldung `qt.qpa.services: Failed to register with host portal` ist harmlos.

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

`--help` zeigt alle Optionen (Layout, Variante, Form, Text, Drehung, Schatten, Deko, Abstand, Rand, Rahmen, Hintergrund, Profil).
`--shape` nimmt auch eine SVG- oder PNG-Datei als eigene Form, `--deko tape|pin|mixed` klebt die Fotos auf,
`--filter bw|sepia|vintage|warm|cool|fade` und `--auto-korrektur` gelten für alle Fotos.

Ganzer Kalender ohne Oberfläche (aus Unterordnern, nach Datum oder aus einem gespeicherten Kalenderprojekt):

```bash
~/collagen/collagen.sh kalender ~/Bilder/Kalender_2027 -o ~/Bilder/Kalender_2027/Export
```

Fotoarchiv analysieren (läuft normalerweise im Docker-Container auf dem NAS):

```bash
~/collagen/collagen.sh archiv analysieren /mnt/nas/Fotos 2026
~/collagen/collagen.sh archiv status /mnt/nas/Fotos
~/collagen/collagen.sh archiv beste /mnt/nas/Fotos "2026/26-01-11 SchneeHerzoBase" -n 10
~/collagen/collagen.sh archiv suchen /mnt/nas/Fotos "Kuchen auf dem Tisch" --ordner 2026/26-07
~/collagen/collagen.sh archiv suchen /mnt/nas/Fotos Dresden --ordner 2026
~/collagen/collagen.sh archiv suchen /mnt/nas/Fotos --wie "2026/26-05-01 Treffen/IMG_1234.jpg" --ordner 2026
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
