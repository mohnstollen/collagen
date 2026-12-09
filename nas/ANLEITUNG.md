# Fotoarchiv auf dem UGREEN NAS analysieren

Das NAS analysiert und bewertet alle Fotos im Hintergrund, beim ersten Mal alle und danach nur noch neue, geänderte und verschobene. Collagen auf dem Laptop zeigt dann pro Ordner sofort die besten Fotos an. Auch das Öffnen eines Ordners geht schneller, weil Bewertung, Gesichter und Vorschaubilder schon fertig auf dem NAS liegen.

Getestet für das **DXP2800** (Intel N100, UGOS Pro) mit der Ordnerstruktur `Fotos/2026/26-01-11 Thema/…`.

## Was auf dem NAS passiert

- Der Docker-Container `collagen-archiv` durchsucht `Fotos/2026` alle 6 Stunden.
- Pro Foto werden Schärfe, Belichtung, Gesichter und ein Ähnlichkeits-Fingerabdruck gemessen. Dazu kommt ein Vorschaubild mit 1600 px.
- **KI-Bewertung** (CLIP-Bildmodell, läuft komplett auf dem NAS, nichts geht ins Internet):
  - eine Ästhetik-Note von 1 bis 10 (LAION-Ästhetikmodell),
  - eine Kategorie wie Landschaft, Menschen, Essen oder Tiere,
  - ein „Bedeutungs-Fingerabdruck“, mit dem dieselbe Szene auch aus einem anderen Blickwinkel erkannt wird.
  - Screenshots, Dokumente, Kassenzettel, Fotos von Bildschirmen und Displays (etwa vom Fahrradcomputer) sowie versehentliche Fotos werden erkannt und nach hinten gestellt, aber nie gelöscht.
- Pro Ordner werden die Fotos gegeneinander bewertet: zur Hälfte technisch (Schärfe, Belichtung, Auflösung), zur Hälfte nach der KI-Ästhetik. Serien und Beinahe-Duplikate werden erkannt, und es entsteht eine Rangfolge: die besten und abwechslungsreichsten zuerst.
- Alles landet im versteckten Ordner **`Fotos/.collagen`**. **Die Fotos selbst werden nie verändert.**
- Verschobene oder umbenannte Fotos erkennt der Container am Inhalt und analysiert sie nicht noch einmal. Das ist praktisch, wenn Fotos aus der Handy-Sicherung in Themenordner einsortiert werden.
- Ein abgebrochener Lauf, etwa durch einen Neustart, macht beim nächsten Mal dort weiter. Zwischenstände erscheinen etwa alle 15 Minuten in Collagen.

**Dauer und Platz:** Mit 3 der 4 Kerne schaffte der DXP2800 ohne KI knapp 10 Fotos pro Sekunde (25.000 Fotos in etwa 45 Minuten). Mit KI-Bewertung rechne ich mit etwa der halben Geschwindigkeit, also 1,5–2 Stunden beim ersten Mal; danach dauert ein Lauf nur noch Minuten. Die Vorschaubilder brauchen etwa 300 KB pro Foto, bei 30.000 Fotos also rund 9 GB. Das Docker-Image ist mit KI-Modell etwa 1,5 GB groß und braucht im Betrieb rund 1 GB Arbeitsspeicher.

## 1. Projekt auf das NAS kopieren

Den Collagen-Ordner (mindestens `pyproject.toml`, `src/`, `nas/` und `.dockerignore`) in die Freigabe **docker** kopieren, sodass dort `docker/collagen/nas/docker-compose.yml` liegt. Im Dateimanager des Laptops geht das zum Beispiel unter `smb://dxp2800-750e.local/docker/`.

## 2. Pfad der Foto-Freigabe prüfen

Die Compose-Datei bindet `/volume1/Fotos` ein. In UGOS unter **Dateien → Rechtsklick auf „Fotos“ → Eigenschaften** nachsehen, ob die Freigabe auf `volume1` liegt. Falls nicht, die Zeile in `nas/docker-compose.yml` anpassen:

```yaml
    volumes:
      - /volume1/Fotos:/fotos
```

Weitere Jahre lassen sich in der Zeile `command` anhängen: `"/fotos", "2025", "2026"`. Ohne Jahreszahl wird alles analysiert.

## 3. Container starten

1. UGOS → **Docker** → **Projekt** → **Erstellen**.
2. Name `collagen-archiv`, Speicherort `docker/collagen/nas`. Die vorhandene `docker-compose.yml` wird übernommen.
3. **Bereitstellen** bzw. **Starten**. Das erste Bauen lädt etwa 600 MB (Programmteile und das KI-Modell mit 351 MB) und dauert ein paar Minuten.

Den Fortschritt zeigt **Docker → Container → collagen-archiv → Protokoll**, zum Beispiel:

```
2026-12-08 02:10:41  1200/29874 Fotos (5.2/s), noch etwa 1 h 32 min
```

Alternativ per SSH auf dem NAS:

```bash
docker exec collagen-archiv python -m collagen archiv status /fotos
```

```bash
docker exec collagen-archiv python -m collagen archiv beste /fotos "2026/26-01-11 SchneeHerzoBase" -n 10
```

## 4. Auf dem Laptop

Collagen findet das Archiv von selbst, sobald ein Ordner aus der Freigabe „Fotos“ geöffnet wird. Das funktioniert unabhängig davon, wie das NAS eingebunden ist.

- **Datei → Beste Fotos aus dem Fotoarchiv …** (Strg+B) öffnet die Übersicht. Links stehen die Ordner, die neuesten oben, mit Suchfeld. Rechts erscheinen die besten Fotos des Ordners, die Anzahl ist einstellbar.
- Fotos lassen sich auf den Fotopool oder die Collage ziehen, doppelklicken oder mit „Ausgewählte in den Fotopool“ übernehmen.
- **★ Favorit** (Taste F) stellt ein Foto immer nach vorne, **Ausblenden** (Taste H) schlägt es nicht mehr vor. Beides wird in `Fotos/.collagen/favoriten.json` gespeichert und bleibt so auch bei einem neuen Laptop erhalten.
- Beim ersten Mal fragt Collagen nach dem Archiv. Dann den Ordner der Freigabe „Fotos“ wählen.

### Freigabe fest einbinden (empfohlen)

Über den Dateimanager (`smb://…`) funktioniert es auch, eine feste Einbindung ist aber spürbar schneller:

```bash
sudo apt install cifs-utils
```

```bash
sudo mkdir -p /mnt/nas/Fotos
```

Zugangsdaten in `~/.smb-nas` ablegen (nur für dich lesbar, `chmod 600 ~/.smb-nas`):

```
username=DEIN_NAS_BENUTZER
password=DEIN_PASSWORT
```

Zeile für `/etc/fstab`. Die IP-Adresse des NAS steht in UGOS unter Systeminformationen → Netzwerk:

```
//IP-DES-NAS/Fotos  /mnt/nas/Fotos  cifs  credentials=/home/DEIN_NAME/.smb-nas,uid=1000,gid=1000,iocharset=utf8,_netdev,noauto,x-systemd.automount  0  0
```

Danach `sudo systemctl daemon-reload`. Die Freigabe wird beim ersten Zugriff automatisch eingebunden.

## Aktualisieren

Neue Collagen-Version nach `docker/collagen` kopieren (vorhandene Dateien ersetzen) und in UGOS unter **Docker → Projekt → collagen-archiv** auf **Neu bereitstellen** klicken. Die Zeile `pull_policy: build` in der Compose-Datei sorgt dafür, dass dabei neu gebaut wird. Ob die neue Version läuft, zeigt die erste Zeile im Protokoll des Containers („Analyse startet: … mit KI-Bewertung“). Wenn sich die Analyse selbst geändert hat, analysiert der Container beim nächsten Lauf alles neu. Das kostet wieder etwa die Zeit des ersten Laufs.

Mit der Version, die die **Suche im Bild** mitbringt, veröffentlicht der Container zusätzlich die „Bedeutungs-Fingerabdrücke“ der KI (etwa 1 KB pro Foto, bei 25.000 Fotos rund 25 MB im Archiv). Neu analysiert wird dafür nichts: Nach „Neu bereitstellen“ sind sie mit dem nächsten Zwischenstand da – spätestens nach dem ersten Lauf, sonst nach 15 Minuten. Bis dahin meldet Collagen bei einer Suche, dass das NAS-Programm aktualisiert werden muss.

Mit der Version, die die **Suche nach Ort** mitbringt, liest der Container einmal die GPS-Position aller Fotos (nur den Dateikopf, nicht das ganze Bild – bei 25.000 Fotos ein paar Minuten) und ordnet ihr den Ort zu: Ortsteil, Gemeinde, Landkreis, Bundesland, Land. Das Ortsverzeichnis steckt im Programm, das NAS fragt dafür keinen Internetdienst. Im Protokoll steht dann etwa „Ortsangaben: 25094 Fotos gelesen, 21000 mit GPS-Position“.

Kam die KI-Bewertung mit dem Update neu dazu, bewertet der Container die schon analysierten Fotos nur nach. Dafür nimmt er die fertigen Vorschaubilder, die Originale werden nicht noch einmal gelesen. Im Protokoll steht dann zum Beispiel „25094 bekommen die KI-Bewertung“.

## Gut zu wissen

- Taucht der Ordner `.collagen/vorschau` in der UGREEN-Fotos-App auf, ihn dort von der Indizierung ausnehmen. Oder auf Vorschaubilder verzichten: `"--vorschau", "0"` in `command`. Dann lädt der Laptop die Vorschauen wieder aus den Originalen.
- Weniger Platz für Vorschaubilder: `"--vorschau", "1024"` (etwa 4 GB für 30.000 Fotos). Für die große Vorschau der Collage nimmt Collagen dann wieder die Originale.
- Auf dem Laptop lässt sich das Archiv mit der Umgebungsvariable `COLLAGEN_KEIN_ARCHIV=1` abschalten.
- Ohne KI-Bewertung analysieren (schneller): `"--ohne-ki"` in `command` ergänzen.
- Modelle und Lizenzen: CLIP ViT-B/32 von OpenAI (MIT-Lizenz) als ONNX-Export des Immich-Projekts; LAION-Ästhetikmodell v1 (MIT-Lizenz).
- Die Suche im Bild läuft auf dem Laptop: Das Sprachmodell (139 MB, mehrsprachiges CLIP von sentence-transformers, Apache-2.0) lädt Collagen beim ersten Suchen einmalig herunter. Das NAS braucht dafür nichts zusätzlich.
