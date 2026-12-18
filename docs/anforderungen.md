# Collage-Tool für Linux – Anforderungen

Stand: 05.12.2026 · Status: v4 – MVP umgesetzt (siehe Abschnitt 16)

## 1. Ziel

Ein Linux-taugliches Tool, das aus per Drag & Drop abgelegten Fotos automatisch druckfertige Collagen erzeugt. Die fertige Collage wird als **ein einzelnes Bild** in Kalender-Editoren (Lidl Fotos und andere Anbieter) eingesetzt. Druckqualität hat Vorrang vor Social-Media-Funktionen.

### Leitprinzipien

- **Druck zuerst:** Zielmaß in mm oder px, Auflösung wird laufend überwacht.
- **Automatisch, aber korrigierbar:** Die App macht einen guten Vorschlag, der Nutzer passt nur noch an.
- **Lokal und offline:** keine Cloud, keine Konten, Originale bleiben unverändert.
- **Kalender-Workflow:** 12 (+1) Collagen in einheitlichem Stil effizient erstellen.

---

## 2. Zielformat und Druckqualität

### 2.1 Formatangabe

- Eingabe der Collagengröße wahlweise in **mm** (plus Ziel-dpi) oder in **Pixel**, jeweils mit automatischer Umrechnung
  - Formel: `px = mm / 25,4 × dpi`
  - Beispiel Lidl Wandkalender A3 hoch: 305,49 × 316,24 mm bei 300 dpi ergibt **3608 × 3735 px**
- Seitenverhältnis sperren oder entsperren
- **Format-Presets** (Anbieterprofile), vom Nutzer anleg- und editierbar
  - Vorbelegt ist **nur** *Lidl Fotos – Wandkalender A3 hoch* (305,49 × 316,24 mm, Endformat ohne Beschnittzugabe; der Editor zeigt keinen Beschnitt-Hinweis). Sperrzonen aus Editor-Screenshot geschätzt: Spiralbindung oben ca. 10 mm über die ganze Breite, Aufhängeloch oben mittig ca. 41 mm breit und 19 mm tief. Sicherheitsabstand 4 mm
  - Weitere Profile legt der Nutzer selbst an (Maße aus dem jeweiligen Editor); Import/Export von Profilen als Datei, damit sie sich teilen lassen
  - Profil enthält: Maße, Beschnittzugabe, Sicherheitsabstand, Sperrzonen, optional max. Dateigröße
- Standard-Seitenverhältnisse als Schnellwahl: 1:1, 4:5, 3:2, 2:1, 16:9, A-Formate

### 2.2 Beschnitt und Sicherheitszonen

- Einblendbare **Hilfslinien**: Endformat, Beschnittzugabe, Sicherheitsabstand
- **Sperrzonen** pro Profil (z. B. Spiralbindung und Aufhängeloch oben mittig), die die Auto-Anordnung meidet
- Warnung, wenn Gesichter im Beschnitt bzw. in einer Sperrzone liegen

### 2.3 Auflösungsprüfung

**Warum die Prüfung im Tool passieren muss:** Die Collage wird immer mit 300 dpi exportiert. Der Anbieter-Editor sieht deshalb ein perfektes Bild und warnt nie – auch wenn ein Foto darin stark vergrößert und unscharf ist. Die Ampel dieses Tools ist die einzige Stelle, an der das auffällt.

- **Effektive Auflösung pro Foto** live berechnen und anzeigen:
  `effektive dpi = sichtbare Pixel des Fotos im Feld / Feldbreite in Zoll` (Zoomen im Feld senkt den Wert)
- **Ampel** pro Foto, Schwellen konfigurierbar. Standardwerte für Wandkalender:

  | Stufe | Schwelle | Bedeutung |
  |---|---|---|
  | Grün | ≥ 200 dpi | auch aus 50 cm Abstand nicht von „perfekt“ zu unterscheiden |
  | Gelb | 120–199 dpi | aus normalem Betrachtungsabstand (≥ 70 cm) unauffällig, aus der Nähe leicht weich |
  | Rot | < 120 dpi | bereits aus normalem Abstand sichtbar unscharf oder pixelig |

  Herleitung: Das Auge löst etwa 1 Bogenminute auf, das entspricht rund `3438 / Abstand in Zoll` dpi: 50 cm → ca. 175 dpi, 70 cm → ca. 125 dpi, 1 m → ca. 87 dpi.
- Gesamtstatus der Collage (das schlechteste Foto bestimmt die Ampel)
- Auto-Layout berücksichtigt die Auflösung: hochauflösende Fotos bekommen bevorzugt die großen Felder
- Zusätzlich zur Pixelzahl die **gemessene Schärfe** (siehe 3.2) einbeziehen: ein leicht unscharfes Foto im größten Feld ebenfalls kennzeichnen
- Hinweis bei typischen „Kleinbildern“: WhatsApp-/Messenger-Bilder (~1600 px lange Kante), Vorschaubilder aus Cloud-Downloads, Screenshots
- Kein stilles Hochskalieren. Optional: **KI-Upscaling** (z. B. Real-ESRGAN, lokal) als bewusste Aktion mit Kennzeichnung
- Funktion **„Druckprobe“**: Ausschnitt der Collage in Originalgröße (100 %) als A4-Seite exportieren, um ihn auf dem Heimdrucker zu prüfen

**Einordnung in der Praxis:** Ein 12-MP-Handyfoto (4032 × 3024 px) über die volle Kalenderhöhe von 316 mm hat noch ca. 320 dpi. In einer Collage mit mehreren Feldern sind solche Fotos fast immer grün. Rot wird es typischerweise nur bei Messenger-Bildern, Vorschaubildern, alten Kameras oder starkem Hineinzoomen.

---

## 3. Fotoauswahl und Import

| Anforderung | Details |
|---|---|
| Drag & Drop | aus dem Dateimanager (Thunar, Nautilus, Dolphin …) ins Fenster, einzeln oder ganze Ordner |
| Weitere Importwege | Dateidialog, Ordner rekursiv, **ZIP-Import** (z. B. Download aus Amazon Photos oder Google Fotos) |
| Formate | JPEG, PNG, WebP, **HEIC/HEIF** (iPhone), TIFF; optional RAW über Vorschau-JPEG |
| EXIF | automatische Drehung nach EXIF-Orientation, Aufnahmedatum auslesen |
| Farbprofile | eingebettete ICC-Profile beachten (iPhone-Fotos sind meist **Display P3**) und korrekt nach sRGB umrechnen |
| Fotopool | Seitenleiste mit allen importierten Fotos, Markierung „verwendet / unverwendet“ |
| Verwalten | Reihenfolge ändern, hinzufügen, entfernen, Foto zwischen Feldern tauschen per Drag & Drop |
| Fokusbild | ein oder mehrere Fotos als „Hauptbild“ markieren, das immer das größte Feld bekommt |
| Muss-Fotos | Fotos festpinnen, damit die Auto-Auswahl sie nie verwirft |
| Ausschließen | Fotos als „nie verwenden“ markieren |

### 3.1 Weg A: Eigene Auswahl (Ordner mit vorsortierten Fotos)

Der Nutzer sucht die Fotos selbst aus, z. B. in **gThumb**, und kopiert die passenden in einen eigenen Ordner (etwa `~/Bilder/Collage_Januar/`). Diesen Ordner öffnet er im Collagen-Tool. Die Fotos landen zunächst **nur im Fotopool**; in die Collage kommen sie erst, wenn der Nutzer sie hineinzieht (Änderung nach dem ersten Praxistest, 05.12.2026).

- **Ordner öffnen**
  - Ordner per Drag & Drop ins leere Fenster ziehen oder über den Dateidialog öffnen
  - Start über die Kommandozeile: `collagen ~/Bilder/Collage_Januar/`
  - Eintrag im Menü „Öffnen mit“ (`.desktop`-Datei mit passenden MIME-Typen). Einzelne in gThumb markierte Fotos, die so übergeben werden, kommen direkt in die Collage
- **Fotos in die Collage bringen**
  - Ein oder mehrere markierte Fotos aus dem Fotopool auf die Collage ziehen: werden hinzugefügt, das Auto-Layout ordnet neu an
  - Mit **Strg** auf ein vorhandenes Foto ziehen: ersetzt dieses Foto
  - Doppelklick im Fotopool: in die Collage bzw. wieder heraus
  - Schaltfläche „Alle in die Collage“
  - Fotos aus dem Dateimanager direkt auf die Collage ziehen: kommen in Pool und Collage
- **Fotos aus der Collage entfernen** (sie bleiben im Fotopool)
  - ×-Knopf, der beim Überfahren eines Fotos erscheint
  - Foto mit Strg zurück in den Fotopool ziehen
  - Entf-Taste oder Rechtsklick „Aus der Collage nehmen“, Doppelklick im Pool, „Collage leeren“
- **Reihenfolge** im Pool wählbar: nach Aufnahmedatum (EXIF), Dateiname, Kopierreihenfolge (Änderungszeit) oder Qualität
- **Ordner beobachten:** Neue Fotos im Ordner erscheinen automatisch im Fotopool (nicht in der Collage); gelöschte verschwinden, und die Collage wird neu angeordnet, falls sie verwendet waren
- **Qualitätsprüfung nur als Hinweis:** Auflösungs-Ampel (2.3) sowie Hinweise auf Unschärfe oder Dubletten werden angezeigt, aber kein Foto wird automatisch entfernt
- **Kopien als Originale:** Das Projekt verweist auf die Dateien im Auswahlordner. Kopieren ändert die Bilddaten nicht, die EXIF-Daten (Aufnahmedatum, Drehung, Farbprofil) bleiben erhalten

### 3.2 Weg B: Automatische Vorauswahl (z. B. 5–7 aus 100)

Die Vorauswahl ist eine Pipeline aus messbaren Kriterien. Sie sortiert zuverlässig schlechte Fotos und Dubletten aus. Welches von mehreren guten Fotos das „schönste“ ist, kann sie nur grob schätzen. Deshalb liefert sie immer einen Vorschlag mit Ersatzkandidaten.

**Schritt 1 – Analyse pro Foto** (einmalig, Ergebnis wird zwischengespeichert)

- Foto in verkleinerter Fassung laden (ca. 1024 px lange Kante; JPEG lässt sich direkt verkleinert dekodieren, das ist schnell)
- Messwerte:

  | Kriterium | Verfahren | Bemerkung |
  |---|---|---|
  | Schärfe | Varianz des Laplace-Filters (OpenCV), **pro Kachel** berechnet, bester Kachelwert zählt; bei erkannten Gesichtern im Gesichtsbereich | Kacheln, damit Porträts mit unscharfem Hintergrund nicht als „unscharf“ gelten |
  | Belichtung | Helligkeitshistogramm: Anteil ausgefressener Lichter und abgesoffener Schatten, mittlere Helligkeit, Kontrastumfang | |
  | Auflösung | Pixelzahl im Verhältnis zur voraussichtlichen Feldgröße | erkennt Messenger- und Vorschaubilder |
  | Gesichter | Gesichtsdetektor YuNet (in OpenCV enthalten, Modell < 1 MB, läuft auf der CPU) | Anzahl, Größe, Lage im Bild |
  | Aufnahmezeit | EXIF-Datum | für Serienerkennung und zeitliche Streuung |
  | Bild-Fingerabdruck | Perceptual Hash (pHash/dHash) | für Dublettenerkennung |

- Schärfe und Belichtung werden **relativ innerhalb des Imports** bewertet (Rang/Perzentil), nicht mit festen Grenzwerten, weil die Rohwerte stark vom Motiv abhängen. Nur klare Ausreißer (deutlich verwackelt, fast schwarz) werden hart aussortiert.

**Schritt 2 – Dubletten und Serien gruppieren**

- Fotos mit geringem Hash-Abstand (z. B. Hamming-Distanz ≤ 10 bei 64-bit-pHash) **oder** Aufnahmezeit innerhalb weniger Sekunden und ähnlichem Hash bilden eine Gruppe
- Pro Gruppe gewinnt das Foto mit dem höchsten Qualitätswert, die übrigen werden zu Ersatzkandidaten

**Schritt 3 – Qualitätswert**

- Gewichtete Summe der normierten Messwerte, z. B. Schärfe 35 %, Belichtung 20 %, Gesichter 20 %, Auflösung 15 %, Sonstiges 10 % (Gewichte konfigurierbar, Startwerte per Test an echten Fotos festlegen)

**Schritt 4 – Auswahl der N Fotos mit Abwechslung**

- Muss-Fotos sind immer dabei, ausgeschlossene nie
- Danach schrittweise das jeweils beste Foto wählen, aber mit Abzug für Ähnlichkeit zu bereits gewählten Fotos (zeitliche Nähe, Hash-Ähnlichkeit). Fachbegriff: *Maximal Marginal Relevance*. Ergebnis: verschiedene Tage und Situationen statt fünfmal dieselbe Szene
- Optional: Mischung aus Hoch- und Querformaten passend zum gewählten Layout, Farbharmonie der Auswahl

**Schritt 5 – Vorschlag anzeigen**

- Ausgewählte Fotos plus je 2–3 Ersatzkandidaten (andere Fotos der Gruppe, nächstbeste Fotos)
- Begründung sichtbar machen (z. B. „unscharf“, „Dublette von …“, „überbelichtet“), damit der Nutzer der Auswahl vertrauen kann
- Nutzer bestätigt, tauscht oder pinnt; Neuberechnung ist sofort möglich, da alle Messwerte zwischengespeichert sind

**Leistung:** Die Analyse läuft im Hintergrund auf mehreren CPU-Kernen; das Tool bleibt währenddessen bedienbar. Ergebnisse werden pro Datei (Pfad + Änderungszeit + Größe) in einem lokalen Cache (SQLite) abgelegt. Für 100 JPEGs ist eine Größenordnung von einigen Sekunden bis unter einer Minute zu erwarten (HEIC ist langsamer); genaue Werte am Prototyp messen.

**Spätere Ausbaustufen (optional, offline):**

- Bildinhaltliche Ähnlichkeit über ein Embedding-Modell (z. B. CLIP über ONNX Runtime) – erkennt „gleiche Szene aus anderem Winkel“, was Hashes nicht können
- Ästhetik-Bewertung über ein vortrainiertes Modell
- Augen-offen-Erkennung über Gesichts-Landmarken

---

## 4. Layouts

### 4.1 Automatische Anordnung

- 1 bis ca. 30 Fotos pro Collage (Raster-Layouts optimiert für 1–9)
- Layout passt sich **dynamisch** an Anzahl und Seitenverhältnis der Fotos an (möglichst wenig Beschnitt)
- Mehrere **Vorschläge** zur Auswahl, Button „Neu würfeln“ (zufallsbasiert, aber reproduzierbar über einen Seed)
- Nach manuellen Änderungen: Felder lassen sich sperren, der Rest wird neu verteilt

### 4.2 Layout-Presets

| Preset | Beschreibung |
|---|---|
| **Raster** | gleichmäßiges Gitter, wählbare Spalten und Zeilen |
| **Justified / Mosaik** | Zeilen mit gleicher Höhe, Fotos behalten ihr Seitenverhältnis (wie Beispielbild „Kinder-Collage“) |
| **Hauptbild + Nebenbilder** | ein großes Foto, mehrere kleine darum herum (links, rechts, oben, unten) |
| **Kreuz und quer / Streuung** | Fotos leicht gedreht und überlappend verteilt, Drehwinkel-Bereich einstellbar |
| **Polaroid** | weißer Rahmen mit breiterem unteren Rand, Schatten, Drehung, optional Beschriftung in Handschrift-Font, Klebeband- oder Pin-Deko (wie Beispielbild „Urlaubs-Polaroids“) |
| **Formen** | Collage in einer Maske: **Herz**, Kreis, Stern, Zahl/Buchstabe (z. B. „2027“), Wolke … (wie Beispielbild „Herz“) |
| **Eigene Form** | eigene SVG- oder PNG-Maske laden |
| **Filmstreifen / Panorama** | Fotos in einer Reihe, gut für 2:1-Querformate |
| **Eigene Vorlagen** | eigene Layouts speichern und wiederverwenden |

### 4.3 Freiform-Canvas

- Fotos frei positionieren, skalieren und drehen
- Magnetische Hilfslinien, Ausrichten und Verteilen, Raster einblendbar

---

## 5. Bildbearbeitung (pro Foto, nicht-destruktiv)

- Bildausschnitt im Feld: **Zoomen und Verschieben** per Maus bzw. Mausrad
- **Smart Crop:** Gesichtserkennung und Motiverkennung (Saliency), damit Gesichter nicht angeschnitten werden (nutzt dieselbe Gesichtserkennung wie 3.2)
- Zuschneiden, Drehen (90° und frei), Spiegeln
- Helligkeit, Kontrast, Sättigung, Wärme, Schärfe
- Filter: Schwarz-Weiß, Sepia, Vintage; optional **einheitlicher Filter für die ganze Collage**
- Auto-Korrektur (Tonwert, Weißabgleich)
- Rote-Augen-Korrektur (optional)
- Alle Bearbeitungen als Parameter speichern, Original bleibt unverändert

---

## 6. Gestaltung

- Abstände zwischen Fotos (in mm oder px), Außenrand separat
- Rahmen: Breite, Farbe, Eckenradius
- Schatten (Richtung, Weichheit, Deckkraft)
- Hintergrund: Farbe, Verlauf, Muster, eigenes Bild, Unschärfe-Hintergrund aus einem Foto
- **Farbpaletten** passend zu Monaten oder Jahreszeiten, automatisch aus den Fotos abgeleitete Akzentfarbe
- **Stilvorlagen**: Abstand, Rahmen und Hintergrund als „Stil“ speichern und auf alle 12 Monate anwenden

---

## 7. Text und Elemente (zurückgestellt)

Entscheidung: vorerst unwichtig, da der Kalender-Editor des Anbieters selbst Text anbietet. Die Architektur (Ebenenmodell) soll Text und Sticker später ohne Umbau erlauben.

- Mehrere Textebenen: Schriftart (Systemschriften plus eigene TTF/OTF), Größe, Farbe, Schatten, Kontur, Ausrichtung, Drehung
- Text auf Pfad (z. B. um eine Herzform)
- Platzhalter-Variablen: `{Monat}`, `{Jahr}`, `{Datum}` für Kalenderserien
- Sticker, Emojis, Formen (Rechteck, Kreis, Linie), Freihand-Zeichnen
- Eigene Bilder als Sticker (PNG mit Transparenz)
- Hinweis bei zu kleinem Text für den Druck (z. B. < 8 pt)

---

## 8. Ebenen

- Fotos (und später Text, Sticker, Formen) als unabhängige Ebenen
- Reihenfolge ändern, sperren, ausblenden, duplizieren, gruppieren
- Deckkraft und Mischmodus pro Ebene (optional)

---

## 9. Kalender-Workflow (Serienmodus)

- **Kalenderprojekt** mit 13 Seiten (Deckblatt + Januar bis Dezember) in einer Übersicht
- Fotos automatisch **nach Aufnahmemonat** (EXIF) oder nach Ordnernamen (`01_Januar` …) zuordnen
- Pro Monat wahlweise eigene Auswahl (3.1, ein Ordner je Monat) oder automatische Vorauswahl (3.2)
- Gemeinsames Format, gemeinsamer Stil, Layout pro Monat variierbar
- Gesamtvorschau aller Monate nebeneinander (einheitliche Wirkung prüfen)
- Prüfung, dass kein Foto doppelt im Kalender vorkommt (optional)
- **Batch-Export** aller Seiten mit sinnvollen Dateinamen (`00_Deckblatt.jpg`, `01_Januar.jpg` …)

---

## 10. Export

- Formate: **JPEG** (Qualität einstellbar, Standard 95), **PNG**, optional **PDF** und TIFF
- Pixelgröße exakt nach Zielformat, dpi-Wert in den Metadaten setzen
- Farbraum **sRGB** (Standard bei Fotodienstleistern), eingebettetes ICC-Profil; Fotos mit anderem Profil (z. B. Display P3) vorher korrekt umrechnen
- Kein Alphakanal im JPEG, Transparenz wird mit Hintergrundfarbe gefüllt
- Optional: maximale Dateigröße des Anbieters berücksichtigen (Qualität automatisch anpassen)
- Exportbericht: Maße, dpi, schlechtestes Foto mit Ampelstatus
- Zusätzlich: Vorschau in niedriger Auflösung (zum Teilen) und **Kontaktbogen** der verwendeten Fotos
- Weitere Seitenverhältnisse für Bildschirm oder Social Media (1:1, 4:5, 9:16, 16:9) als Nebenfunktion

---

## 11. Projektverwaltung

- Automatisches Speichern, Entwürfe, Projekt duplizieren
- Rückgängig/Wiederholen mit langer Historie
- Projektdatei (z. B. JSON) referenziert die Originalfotos per Pfad, kein Kopieren
- **Fehlende Dateien neu verknüpfen**, wenn Fotos verschoben wurden
- Optional: Projekt „einpacken“ (Projekt plus Fotos als ZIP für Backup oder Umzug)

---

## 12. Bedienung

- Drag & Drop überall: Fotopool → Feld, Feld ↔ Feld, Dateimanager → Feld
- Tastaturkürzel (Löschen, Duplizieren, Zoom, Rückgängig)
- Zoomstufen inkl. „100 % Druckgröße“ zur Schärfeprüfung
- **Druckvorschau** mit Beschnitt und Sperrzonen, optional als Mockup (Kalender an der Wand)
- Helles und dunkles Design
- Deutsch als Oberflächensprache, Übersetzungen vorbereitet

---

## 13. Technik und Plattform

**Entscheidung: Desktop-App.**

- Läuft unter **Linux** (X11 und Wayland), Debian-basiert getestet
- Komplett **offline**, keine Telemetrie
- Technologie:
  - **Python + PySide6 (Qt 6)** für die Oberfläche
  - **Pillow** + **pillow-heif** für Laden und Export (inkl. ICC-Umrechnung über `ImageCms`)
  - **OpenCV** + **NumPy** für Schärfe, Belichtung, Gesichtserkennung (YuNet)
  - **imagehash** für Dublettenerkennung
  - SQLite für den Analyse-Cache
  - Verteilung als **AppImage** oder **Flatpak**
- Architektur: **Rendering-Kern und Analyse getrennt von der Oberfläche** (eigenes Python-Paket). Das ermöglicht Tests ohne GUI und später die CLI.
- Performance: flüssig mit 100+ Fotos durch Vorschau-Proxies; Export rechnet mit den Originalen
- Speicher: Die Zielcollage (ca. 3600 × 3700 px) belegt nur rund 40 MB; Originale werden beim Export nacheinander geladen und sofort wieder freigegeben. Kachel-Rendering ist bei Kalenderformaten nicht nötig.

---

## 14. Priorisierung

| Priorität | Umfang |
|---|---|
| **MVP** | Formatangabe mm/px mit Profilen (vorbelegt nur Lidl A3 hoch, eigene Profile anlegbar), Drag & Drop, **eigene Auswahl per Ordner (Weg A) inkl. Kommandozeilen-Start und „Öffnen mit“**, Auto-Layout Raster/Mosaik/Hauptbild, Zoomen und Verschieben im Feld, Abstände/Rahmen/Hintergrund, Auflösungs-Ampel, Sicherheitszonen, JPEG/PNG-Export in sRGB, Projekt speichern, Rückgängig, **Vorauswahl Stufe 1:** Fotopool nach Qualität sortieren, Dubletten/Serien zusammenfassen, Unscharfes und Fehlbelichtetes markieren |
| **Version 2** | **Vorauswahl Stufe 2:** automatische Auswahl von N Fotos mit Abwechslung und Ersatzkandidaten; ~~Polaroid, Kreuz und quer, Formen (Herz …), Smart Crop mit Gesichtserkennung, Kalender-Serienmodus mit Batch-Export~~ (umgesetzt, siehe 16) |
| **Später** | Text und Sticker, Zeichnen, Ebenen-Mischmodi, eigene Masken, KI-Upscaling, CLIP-Ähnlichkeit/Ästhetik-Bewertung, PDF/TIFF, Mockup-Vorschau, CLI |

---

## 15. Entscheidungen und offene Fragen

### Entschieden (05.12.2026)

| Frage | Entscheidung |
|---|---|
| Desktop-App oder Web-App? | **Desktop-App** (Python + PySide6) |
| Weitere Anbieterprofile? | Vorerst keine; nur Lidl A3 hoch vorbelegt, eigene Profile anlegbar |
| Mindestauflösung („rot“)? | Standard **< 120 dpi** rot, 120–199 gelb, ≥ 200 grün; konfigurierbar (Herleitung in 2.3) |
| Auswahl selbst treffen? | **Ja, Weg A** (3.1): Fotos in gThumb aussuchen, in einen Ordner kopieren, Ordner an das Tool übergeben. Gehört zum MVP |
| Vorauswahl im MVP? | Vorschlag: **Stufe 1** (Sortieren, Dubletten, Unschärfe) im MVP, **Stufe 2** (automatische Auswahl von N) in Version 2 |
| Text und Sticker? | Vorerst unwichtig, nach „Später“ verschoben |

### Entschieden (18.12.2026, nach dem Kalender 2027)

| Frage | Entscheidung |
|---|---|
| Ampel-Schwellen per Probedruck bestätigen? | Entfällt: Lidl Fotos bietet keinen einfachen Probedruck; Schwellen bleiben wie in 2.3 |
| Vorauswahl am echten Monat | Hängt von der Fotoanzahl ab: Bei vielen Fotos im Monat ist es einfacher, in die einzelnen Tage (Ordner) zu gehen und dort die Auswahl zu nehmen, statt aus dem ganzen Monat |
| Paketformat | **Flatpak** |

### Noch offen

- nichts (Flatpak umgesetzt, siehe 16)

---

## 16. Umsetzungsstand (09.12.2026)

| Bereich | Stand |
|---|---|
| Profile | Lidl A3 hoch vorbelegt (Endformat, Sperrzonen geschätzt), eigene Profile mit Eingabe in mm oder px, Seitenverhältnis-Sperre und Schnellwahl, Import/Export |
| Import | Ordner (Weg A) füllt den Fotopool; Fotos per Drag & Drop in die Collage (Strg: ersetzen), ×-Knopf zum Entfernen; Ordner per Drag & Drop, Dialog, Kommandozeile, „Öffnen mit“ (`install-desktop.sh`); JPEG, PNG, WebP, TIFF, HEIC; EXIF-Drehung und -Datum; ICC-Profile und Display P3 → sRGB |
| Ordner beobachten | neue Fotos erscheinen automatisch im Fotopool, gelöschte verschwinden; Ausschnitte bleiben erhalten; mehrere Ordner pro Collage/Seite („Weiteren Ordner hinzufügen“, Abfrage Hinzufügen/Neu beginnen), alle beobachtet und im Projekt gespeichert |
| Layouts | Raster (auch feste Spaltenzahl), Mosaik, Hauptbild, Nebeneinander, Kreuz und quer (Drehwinkel einstellbar), Polaroid (gestreut/geordnet), Formen (Herz, Kreis, Stern, Text/Zahl wie „2027“); Vorschläge mit Vorschau, „Neu würfeln“ per Seed, Reihenfolge optional beibehalten; Sperrzonen, Auflösung und Hauptbild fließen in die Bewertung ein |
| Bearbeitung | Zoomen/Verschieben im Feld, Tauschen bei gleichem Layout (⇄-Griff, Strg+Ziehen, Kontextmenü „Mit anderem Feld tauschen“ + Zielklick), Verschieben innerhalb einer Reihe/Spalte samt Boxgröße (Ablegen auf ein Foto derselben Reihe, Umschalt = tauschen), Ersetzen aus dem Pool oder Dateimanager, „Ersetzen durch ähnliches Foto“, Hauptbild, nach vorne/hinten, Rückgängig/Wiederholen |
| Freiform | Fotos frei verschieben, skalieren (Seitenverhältnis fest, mit Umschalt frei) und drehen (Einrasten bei 0°/15°); bleibt im Satzbereich; bearbeitete Fotos werden gesperrt und behalten ihren Platz, die übrigen werden im freien Raum angeordnet |
| Gestaltung | Abstand, Außenrand, Rahmen (Breite, Farbe), Eckenradius, Schatten, Hintergrund (Farbe, Verlauf, Bild, Unschärfe aus Foto), Deko (Klebeband, Pinnnadeln, gemischt; deterministisch pro Foto, in Vorschau und Export gleich) |
| Formen | Herz, Kreis, Stern, Text/Zahl und eigene Formen aus SVG (über Qt) oder PNG/JPG (Alpha-Kanal oder dunkle Form auf hellem Grund, Löcher werden erkannt); auch per CLI `--shape datei.svg` |
| Druckprobe | PDF auf A4 mit einem Ausschnitt in Originalgröße (300 dpi) um das gewählte Foto, Messbalken 50 mm und Druckhinweis |
| Design | Ansicht → Design: System, Hell, Dunkel (Fusion-Palette, wird gespeichert) |
| Bildkorrektur | nicht-destruktiv: einheitlicher Filter (Schwarz-Weiß, Sepia, Vintage, Sommer, Winter, Matt) mit Stärke, Auto-Korrektur (Tonwert, Weißabgleich), Helligkeit, Kontrast, Sättigung, Wärme für alle Fotos (im Kalender alle Seiten); pro Foto zusätzlich mit Vorher/Nachher-Dialog; in Vorschau, Seitenleiste und Export gleich; CLI `--filter`, `--auto-korrektur` |
| Stilvorlagen und Farben | 7 mitgelieferte und eigene Stilvorlagen (Abstände, Rahmen, Schatten, Deko, Hintergrund, Filter), im Kalender für alle Seiten; Farbvorschläge aus den Fotos (k-means, Akzentfarbe) für Hintergrund, Verlauf und Rahmen; Farben der Jahreszeit pro Monat |
| Prüfung | Ampel pro Foto und gesamt, Schwellen einstellbar, Hilfslinien für Beschnitt/Sicherheitsabstand/Sperrzonen |
| Export | JPEG (Qualität, 4:4:4) und PNG in exakter Pixelgröße, sRGB-ICC eingebettet, dpi-Metadaten, Exportbericht |
| Projekt | `*.collagen` (JSON, relative Pfade), fehlende Dateien neu verknüpfen |
| Vorauswahl Stufe 2 | „Auswählen …“: N Fotos automatisch (Vorschlag ≈ 8,5 × 8,5 cm pro Foto), je Serie das beste, ohne unscharfe/fehlbelichtete, über die Aufnahmezeit verteilt (gleich große Zeitabschnitte), Hauptbilder immer dabei; Warnung ab 25 Fotos bei „Alle in die Collage“ mit Größenangabe; Ersatzkandidaten aus Serie, Bildähnlichkeit und Aufnahmezeit |
| Vorauswahl Stufe 1 | Schärfe, Belichtung, Serien/Dubletten (pHash + Aufnahmezeit), Qualitätswert, Sortierung, „Serien zusammenfassen“, Sammelaktionen; Analyse im Hintergrund mit Cache |
| Zuschneiden | Dialog mit dem ganzen Foto (Vorschau-Proxy, mit Korrektur) und Rahmen: verschieben, Ecken/Kanten ziehen, neu aufziehen, Drittel-Linien; „Seitenverhältnis des Feldes beibehalten“ (Standard, gemerkt) → Rahmen in Feldform, Collage bleibt; frei → Neuanordnung bei > 2 % anderer Form. Nicht-destruktiv: `trims` je Foto im Projekt (x0, y0, x1, y1 relativ), der Abschnitt gilt als Foto (Seitenverhältnis/Pixel für Layout und dpi, Gesichter umgerechnet, Export/Canvas/Seitenvorschau schneiden aus dem Original bzw. Proxy); Hand-Ausschnitt wird beim Zuschneiden verworfen; „Zuschnitt aufheben“ |
| Ähnliches Foto einsetzen | Dialog statt Untermenü: Kandidaten als Vorschau 140–400 px (Regler, Strg+Mausrad, gemerkt), jetziges Foto zum Vergleich, Leertaste Großansicht (Enter setzt ein), Doppelklick/Enter einsetzen; Fenstergröße auf den Bildschirm begrenzt |
| Smart Crop | Gesichtserkennung (YuNet, OpenCV, lokal) in der Hintergrundanalyse mit Cache; automatischer Ausschnitt hält Gesichter samt Haaren und Kinn im Feld; Layout-Bewertung und Zuordnung vermeiden Felder, die Gesichter abschneiden; Handausschnitt hat Vorrang, Zurücksetzen führt zum Smart Crop; abschaltbar; auch in Export, CLI und Vorschauen |
| Kalender-Serienmodus | 13 Seiten (Deckblatt, Januar–Dezember) in einer Projektdatei; Zuordnung über Unterordner (`01_Januar`, `Januar`, `2027-03` …) oder Aufnahmedatum (optional Jahr); gemeinsames Format, Gestaltung, Ampel und Exportqualität, Layout pro Seite; Seitenleiste mit Vorschau, Ampel und Doppelt-Warnung; Gesamtvorschau; Fotos per Drag & Drop auf andere Seiten; Warnung bei doppelten Fotos (abschaltbar); Batch-Export `00_Deckblatt.jpg` … mit Bericht; Seiten werden nach Format-/Abstandsänderungen automatisch neu angeordnet; Rückgängig über Seiten hinweg; gemeinsamer Fotopool (Ordner für alle Seiten, beobachtet), Markierung „auch: Jan, Mär“ für schon verwendete Fotos |
| Fotoarchiv (NAS) | `collagen archiv analysieren WURZEL [ORDNER…]` im Docker-Container (DXP2800, `nas/`): inkrementell, fortsetzbar, verschobene Fotos werden am Inhalt erkannt, Vorschaubilder 1600 px, Bewertung und Rangfolge pro Ordner (beste und abwechslungsreichste zuerst: Serien und Ähnliche nach hinten), Schnappschuss für Leser alle 15 min; Laptop findet das Archiv über `.collagen` oberhalb des Ordners, übernimmt Fotodaten, Analyse und Vorschauen (Pfade relativ zur Freigabe, Prüfung über Größe und Datum); „Beste Fotos“ mit Baum Jahr → Monat → Ordner (Monat aus Ordnername `YY-MM-DD`/`YYYY-MM` oder Aufnahmedatum), Suche, „Beste zeigen“, Favoriten/Ausblenden (`favoriten.json` neben dem Archiv); Monat/Jahr: ordnerübergreifende Rangfolge (Ordner-Bewertung + absolute KI-Note, über die Tage verteilt); Filter KI-Note ab (1–10), Kategorie, Gesichter (aus der vorhandenen Gesichtserkennung: mit ab ≈ 4 % × 4 %, ohne, Porträt ab ≈ 17 % × 17 % und höchstens 2 Gesichter, Gruppe ab 3), Screenshots & Co., Ausgeblendete mit Zählanzeige; Note und Kategorie unter jedem Foto, Ordner ohne KI-Bewertung grau |
| Suche im Bild (Freitext) | NAS veröffentlicht die CLIP-Embeddings im Schnappschuss (float16, ≈ 1 KB/Foto); Laptop: mehrsprachiges Textmodell `sentence-transformers/clip-ViT-B-32-multilingual-v1` (Apache-2.0, auf den CLIP-ViT-B/32-Textteil destilliert, 8-Bit-ONNX 135 MB + Tokenizer + Projektion, beim ersten Suchen geladen, feste Revision mit SHA-256), `onnxruntime` + `tokenizers` als Extra `suche`; Anfrage = Mittel aus Text und „ein Foto von <Text>“, Relevanz = Ähnlichkeit minus Ähnlichkeit zu „etwas“; Schwellen weit/normal/eng = 0,012/0,019/0,028 (auf Testfotos: normal ≈ 94 % Trefferquote, ≈ 3 % Fehltreffer); Suche wirkt im gewählten Ordner/Monat/Jahr, passendste zuerst, mit allen Filtern kombinierbar (Screenshots & Co. werden dabei nicht ausgeblendet); `collagen archiv suchen WURZEL TEXT [--ordner] [--treffer]`. Grenzen: Spitznamen/seltene Wörter („Trabi“) kennt das Modell kaum – Beschreibung hilft („Trabant Auto“) |
| Suche nach Ort | NAS liest einmal je Foto die GPS-Position aus dem EXIF-Kopf (Tabelle `geo`: lat, lon, Ort; < 0,1 ms + Plattenzugriff je Foto) und ordnet den Ort zu: Ortsverzeichnis `data/orte.npz` (3,5 MB) aus GeoNames (CC BY 4.0, `tools/make_places.py`): Deutschland alle bewohnten Orte (auch Stadtteile) mit Gemeinde/Landkreis/Bundesland, sonst Orte ab 1000 Einwohnern (ohne Stadtteile) mit Region und Land, deutsche Namen; nächster Ort per Raster (0,25°), Ort nur bis 8 km (Ausland 30 km). Neues Verzeichnis → `GEO_VERSION` erhöhen, dann nur Neuzuordnung aus den gespeicherten Positionen. Laptop: Ortsname im Suchtext (längster Treffer, spezifischste Ebene; Groß/klein, Akzente, ß egal; „Landkreis“/„Provinz“ … optional; „in/bei/aus“ davor wird entfernt) → Filter auf die Fotos dort, Rest des Textes geht an die Bildsuche; nur Orte mit Fotos im gewählten Bereich zählen; Anführungszeichen erzwingen die Bildsuche; Aufnahmeort im Tooltip; `archiv suchen … Dresden`, `archiv status` zeigt „mit Ortsangabe“ |
| Ähnliche suchen / Trefferauswahl | Beispielfotos (Auswahl, Taste S, `--wie`) → Mittel ihrer Embeddings; Relevanz einheitlich skaliert (1,0 = Schwelle „normal“): Text (Δ)/0,019, Bild (Kosinus − 0,60)/(0,76 − 0,60); Text + Beispiel = Mittel beider. Gemessen an 1600 Autofotos (Stanford Cars, Marke finden, mittlere AP): Text 0,74, 1 Beispiel 0,48, 3 Beispiele 0,60, Text + 1 Beispiel 0,77, Text + 3 Beispiele 0,78. Schwelle zusätzlich relativ: höchstens 2,1 (eng 1,6) unter dem 5.-besten Treffer des Bereichs (Beispielfotos zählen nicht) – „Mercedes“ unter Autos: Präzision 10 % → 45 % bei 92 % Trefferquote, Testfotos unverändert; „Weit“ ohne relative Grenze. Die Suche bleibt beim Wechsel von Ordner/Monat/Jahr bestehen; ohne Text kein Sprachmodell nötig |
| Fotopool aufräumen | „Unbenutzte Fotos aus dem Pool entfernen …“ (Bearbeiten, Rechtsklick im Pool): entfernt alle Fotos ohne Feld in der Collage, im Kalender wahlweise nur diese Seite oder alle (gemeinsamer Pool: Fotos, die auf keiner Seite verwendet werden); entfernte Fotos stehen unter `dismissed` im Projekt, beobachtete Ordner und der gemeinsame Pool holen sie nicht zurück, erneutes Hinzufügen von Hand hebt das auf; rückgängig machbar |
| Vorschaugröße und Großansicht | Fotopool: Vorschaubilder 80–400 px (Regler, Strg+Mausrad, gespeichert); Großansicht (Leertaste) aus den 1600-px-Proxies bzw. NAS-Vorschauen, Pfeiltasten/Mausrad blättern, Enter = verwenden/herausnehmen bzw. in den Fotopool, Strg+Enter = markiertes Collagefoto ersetzen, F = Favorit; Infos zu Datum, Größe, Qualität, Serie, KI-Note; erneutes Öffnen eines Ordners holt aus dem Pool entfernte Fotos zurück |
| Beste Fotos in der Seitenleiste | Kein eigenes Fenster mehr: Reiter „Fotopool“ und „Beste Fotos“ in der linken Leiste (Strg+B wechselt; Reiter öffnet sich beim Darüberziehen), Fotos von dort direkt auf die Collage ziehen; für 1366 × 768: Ordnerbaum klappt nach Wahl (Doppelklick/Enter/Esc) ein, Knopf zeigt Jahr/Monat/Ordner; Filter eingeklappt mit Zeile der aktiven Filter; Vorschau 100–220 px (Regler, Strg+Mausrad, gespeichert); „Beste zeigen“ 3–500 oder „alle“ (gespeichert); Tasten F/H/S/O/Leertaste/Enter nur im Raster (kein Konflikt mit Freiform/Hauptbild); ✓ für Fotos, die schon in einer Collage stecken (Tooltip: Kalenderseiten); rechte Leiste mit F9 ausblendbar; Fenstergröße beim ersten Start passend zum Bildschirm, Leistenbreiten/-sichtbarkeit gespeichert |
| Format-Filter (Beste Fotos) | Alle / nur Hochformat / nur Querformat (Taste O), nach Größe mit EXIF-Drehung; quadratische Fotos gehören zu keinem |
| Projekt öffnen | Fotoinfos werden im Hintergrund gelesen (Fortschrittsfenster mit Zähler und Abbrechen, Fenster bleibt bedienbar); Archiv-Schnappschuss wird ohne Sperre und bei vorhandener Kopie im Hintergrund aktualisiert; Hänger über 5 s werden mit Aufrufstapel in `~/.cache/collagen/haenger.log` protokolliert |
| KI-Bewertung (NAS) | CLIP ViT-B/32 (ONNX, onnxruntime, nur Bildteil) im Docker-Image; LAION-Ästhetik v1 (linear) → Note 1–10; Kategorien per Zero-Shot (Textseite vorab mit `tools/make_clip_categories.py` berechnet), unerwünschte (Screenshot, Dokument, Beleg, Display, Etikett/Code, versehentlich) werden abgewertet und markiert; Bewertung = ½ Technik + ½ Ästhetik (absolut und im Ordner); Rangfolge bestraft gleiche Szenen (Kosinus ≥ 0,82); bestehende Archive werden aus den Vorschaubildern nachbewertet; Embeddings gehen mit in den Schnappschuss (für die Suche); Laptop übernimmt Note, Kategorie und Markierung auch für Fotopool und Auto-Auswahl |
| CLI | `collagen.sh render ORDNER -o datei.jpg`, `collagen.sh kalender HAUPTORDNER -o EXPORTORDNER`, `collagen.sh archiv analysieren` / `status` / `beste` |
| MVP-Reste (umgesetzt) | Felder sperren (Platz und Größe bleiben, übrige Fotos werden im freien Raum neu verteilt; auch bei Polaroid/Kreuz und quer), automatisches Speichern (Wiederherstellungsdatei, Angebot nach Absturz), Zoom „ganze Seite“/„100 % Druckgröße“ mit Strg+Mausrad und Verschieben, maximale Dateigröße beim Export (JPEG-Qualität wird gesenkt), Polaroid-Beschriftung in Handschrift (Caveat, OFL) |
| Flatpak | `flatpak/io.github.mohnstollen.Collagen.yml` auf `org.kde.Platform` 6.10 mit `io.qt.PySide.BaseApp` (PySide6 6.10, numpy, Python 3.13); übrige Pakete als feste Wheels mit SHA-256 (`flatpak/python-deps.json`, erzeugt von `tools/make_flatpak_deps.py`, ohne Abhängigkeiten, die nur Werkzeuge brauchen); QtWebEngine und Bauwerkzeuge entfernt (≈ 650 MB installiert, Bundle ≈ 140 MB); Zugriff auf Home, `/mnt`, `/media`, `/run/media`, GVFS und Netz (Suchmodell); Einstellungen, Profile und Caches in `~/.config|.cache|.local/state/collagen` wie ohne Flatpak; `flatpak/bauen.sh` baut und installiert, `--bundle` erzeugt `collagen.flatpak`; alle Tests laufen im Flatpak |

**Noch nicht umgesetzt:** alles aus „Später“.
