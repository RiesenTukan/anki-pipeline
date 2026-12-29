# Anki-Pipeline: Vorlesungsfolien → Anki-Karteikarten

Du legst die Folien einer Vorlesung als PDF in einen Ordner, startest einen Befehl, und die Karteikarten landen sortiert nach Fach und Thema (oder Vorlesung) direkt in Anki. Claude liest dabei die Folien (auch Diagramme und Formeln), gleicht sie mit deinen Altklausuren ab und merkt sich pro Fach, welche Konzepte schon abgedeckt sind. So entstehen keine doppelten Karten, und spätere Vorlesungen bauen auf früheren auf.

```
Uni
├── Datenbanken          (deck_modus: thema)
│   ├── Normalisierung
│   ├── SQL
│   └── Transaktionen
└── Numerik              (deck_modus: vorlesung)
    ├── VL01
    └── VL02
```

**Was die Karten auszeichnet**

- Kein Vorwissen nötig: Jeder Fachbegriff wird erklärt, bevor er benutzt wird. Die Karten kommen in Lernreihenfolge (Grundbegriffe zuerst).
- Priorisiert: `Prio::A` = kommt in Altklausuren vor, `Prio::B` = zentral fürs Verständnis. Randdetails bekommen keine Karte.
- Gemischte Kartentypen: Definition, Warum/Wozu, Vergleich, Lückentext für Formeln, kleine Rechenaufgaben mit Lösungsweg.
- Formeln in MathJax, Quelle (`VL05, Folie 12`) auf jeder Karte.
- Deutsch oder Englisch, pro Fach oder pro Lauf umschaltbar.

## Voraussetzungen

- Python 3.10 oder neuer
- [Anki](https://apps.ankiweb.net/) (Desktop), am bequemsten mit dem Add-on **AnkiConnect**. Es geht auch [ohne Add-on](#gut-zu-wissen).
- Zugang zu Claude, eine der beiden Varianten:
  - **Abo** (Standard): [Claude Code](https://docs.claude.com/en/docs/claude-code) installiert und mit deinem claude.ai-Konto (Pro/Max) eingeloggt. Kein API-Key nötig.
  - **API**: ein API-Key von [console.anthropic.com](https://console.anthropic.com). Abgerechnet wird pro Anfrage.

## Einrichtung (ca. 15 Minuten)

1. Repo klonen und Pakete installieren:
   ```bash
   git clone https://github.com/RiesenTukan/anki-pipeline.git
   cd anki-pipeline
   python3 -m venv .venv
   source .venv/bin/activate        # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   ```
2. Konfiguration anlegen:
   ```bash
   cp config.example.yaml config.yaml
   ```
   Trage in `config.yaml` deine Fächer ein (siehe [Fächer konfigurieren](#fächer-konfigurieren)). Die Datei bleibt lokal und wird nicht ins Repo eingecheckt.
3. In Anki **AnkiConnect** installieren: *Extras → Erweiterungen → Erweiterungen herunterladen*, Code `2055492159`, dann Anki neu starten. Ohne Add-on stattdessen einmal `notiztypen.apkg` importieren (siehe [Gut zu wissen](#gut-zu-wissen)).
4. Claude-Zugang wählen (`backend` in `config.yaml`):
   - `abo`: einmal `claude` im Terminal starten und einloggen.
   - `api`: API-Key setzen.
     - macOS/Linux: `export ANTHROPIC_API_KEY=sk-ant-...` (dauerhaft in `~/.zshrc` bzw. `~/.bashrc`)
     - Windows: `setx ANTHROPIC_API_KEY "sk-ant-..."` und Terminal neu öffnen
5. Anki geöffnet lassen und ausführen:
   ```bash
   python anki_pipeline.py init
   ```
   Das legt pro Fach den Ordner `faecher/<fach>/` an (mit `inbox/`, `processed/`, `altklausuren/`) und in Anki die Notiztypen `Pipeline Basic` und `Pipeline Cloze` sowie die Fach-Decks. Ohne Add-on legt `init` nur die Ordner an; die Meldung „Anki nicht erreichbar“ kannst du dann ignorieren.
6. Optional, aber empfohlen: Altklausuren und Übungen mit Musterlösung nach `faecher/<fach>/altklausuren/` legen (PDF, TXT oder MD). Ohne sie funktioniert es auch, die Priorisierung ist dann aber weniger treffsicher.
7. In Anki unter *Deck-Optionen*:
   - *Erweitert*: **FSRS** aktivieren, gewünschte Behaltensrate ca. 0,9.
   - *Anzeigereihenfolge*: **Einsammelreihenfolge für neue Karten** passend zum `deck_modus` des Fachs stellen. Es zählt die Einstellung des Decks, das du zum Lernen anklickst.
     - `thema`: *Positionsnummer (aufsteigend)*. Dann kommen die Karten in der Reihenfolge, in der sie aufeinander aufbauen, statt Unterdeck für Unterdeck.
     - `vorlesung`: *Stapel*. Dann kommt VL01 vor VL02, auch wenn du die Vorlesungen nicht der Reihe nach verarbeitet hast.
     - Nutzen deine Fächer verschiedene Modi, gib einem davon vorher in den Deck-Optionen ein eigenes Stapelprofil (*Stapelprofil hinzufügen*). Sonst gilt jede Änderung für alle Decks mit demselben Profil.

## Fächer konfigurieren

```yaml
deck_wurzel: Uni             # oberstes Deck in Anki
karten_pro_vl: 15-30         # Zielmenge pro Vorlesung
faecher:
  numerik:                   # Kürzel, wird zum Ordnernamen
    name: Numerik            # Deckname in Anki
    sprache: de              # de | en | auto (= Sprache der Folien)
    deck_modus: vorlesung    # thema | vorlesung
    rechenanteil: hoch       # niedrig | mittel | hoch
    schwerpunkt: 'ODE-Löser, Stabilität, Fehlerabschätzung'   # optional
```

- `deck_modus`: in welches Unterdeck die Karten kommen, pro Fach einstellbar. `thema` (Standard) = `Uni::Numerik::ODE-Löser`, `vorlesung` = `Uni::Numerik::VL05`. Inhalt und Tags der Karten sind in beiden Modi gleich. Nachträglich umstellen: siehe [Gut zu wissen](#gut-zu-wissen).
- `rechenanteil`: wie viele Rechen- und Anwendungskarten. `niedrig` = nur, wenn sie in den Altklausuren vorkommen, `hoch` = etwa ein Drittel.
- `schwerpunkt`: freier Text, der direkt an Claude geht. Hier kannst du zum Beispiel beschreiben, was in deinem `altklausuren/`-Ordner liegt, wie die Klausur fragt oder dass ein PDF ein ganzes Kapitel enthält und daher mehr Karten braucht.
- `modell`: welches Claude-Modell genutzt wird (Standard `claude-sonnet-5-5`).

Neues Fach: Block ergänzen, dann `python anki_pipeline.py init`.

## Wöchentlicher Ablauf

| Wann | Was | Befehl |
|---|---|---|
| Nach der Vorlesung | Folien-PDF nach `faecher/<fach>/inbox/` legen. Der Dateiname braucht die VL-Nummer (`VL05_Normalisierung.pdf`, `lecture-5.pdf`) | |
| | Alles verarbeiten (Anki muss offen sein) | `python anki_pipeline.py run` |
| | In Anki *Durchsuchen* mit Suche `tag:pipeline::neu`: schwache Karten löschen, den Rest kurz prüfen, danach den Tag entfernen | |
| | Bei „Unklar“-Meldungen in der Ausgabe: Stelle nachlesen, ggf. Fehlerkarten anlegen | |
| Nach dem Übungsblatt | Fehlerkarten aus eigenen Fehlern | `python anki_pipeline.py fehler --fach numerik --vl 5 "Bei RK4 die Gewichte 1/6, 2/6 vertauscht"` |
| Jederzeit | Überblick über Themen und offene PDFs | `python anki_pipeline.py status` |

Verarbeitete PDFs wandern nach `processed/`. Jede Karte hat Tags wie `VL05`, `Prio::A`, `Typ::Vergleich`, `Thema::Normalisierung`, `Sprache::de`. Kurz vor der Klausur lohnt sich ein gefiltertes Deck mit `deck:"Uni::Numerik" (tag:Prio::A OR tag:Fehler::*)`.

### Alle Befehle

```bash
python anki_pipeline.py init                       # Ordner, Notiztypen, Decks anlegen
python anki_pipeline.py run                        # alle inbox-PDFs aller Fächer
python anki_pipeline.py run --fach numerik         # nur ein Fach
python anki_pipeline.py run --vl 7                 # VL-Nummer erzwingen
python anki_pipeline.py run --nur-tsv              # nicht an Anki senden, nur Datei schreiben
python anki_pipeline.py fehler --fach numerik --vl 5 --datei fehler.txt
python anki_pipeline.py sprache numerik en         # Standardsprache ändern
python anki_pipeline.py status
```

`python anki_pipeline.py <befehl> -h` zeigt alle Optionen.

## Deutsch und Englisch

- Standard pro Fach: `python anki_pipeline.py sprache numerik en`
- Nur für einen Lauf: `python anki_pipeline.py run --lang en`
- Eine schon verarbeitete VL zusätzlich in der anderen Sprache:
  `python anki_pipeline.py run --fach numerik --datei faecher/numerik/processed/VL05_ODE.pdf --lang en`

Die Themen (bei `deck_modus: thema` die Unterdecks) bleiben immer in der Standardsprache des Fachs, damit beim Wechseln keine doppelten Themen entstehen. Fachbegriffe ergänzt Claude in der jeweils anderen Sprache in Klammern. Wer nur eine Sprache lernen will, filtert in Anki mit `tag:Sprache::en`.

## Gut zu wissen

- **Ohne Add-on:** Importiere einmalig `notiztypen.apkg` aus diesem Ordner (Doppelklick). Das legt die Notiztypen `Pipeline Basic` und `Pipeline Cloze` an; das mitgelieferte Beispieldeck kannst du danach löschen. Ab dann lassen sich alle Dateien aus `output/` über *Datei → Importieren* einlesen. Fehlen die Notiztypen, meldet Anki „Notiztyp fehlt“. Wer eine txt-Datei von dir bekommt, braucht `notiztypen.apkg` ebenfalls einmal.
- **Ohne laufendes Anki:** Dann schreibt die Pipeline nur eine Datei unter `output/<fach>/`. Die kannst du später über *Datei → Importieren* einlesen; Deck, Notiztyp und Tags stehen schon drin.
- **Duplikate** (gleiche Vorderseite) werden beim Senden an Anki übersprungen.
- **Große PDFs** werden automatisch in Teile zerlegt: bei `backend: abo` über 10 Seiten, bei `backend: api` über 90 Seiten.
- **Gedächtnis pro Fach:** `faecher/<fach>/register.json` enthält Themen und abgedeckte Konzepte. Ist ein Thema falsch benannt, kannst du es dort umbenennen; die bestehenden Anki-Decks (bei `deck_modus: thema`) benennst du in Anki selbst um.
- **`deck_modus` wechseln:** Gilt nur für neue Karten. Vorhandene verschiebst du in Anki unter *Durchsuchen*, der Lernfortschritt bleibt dabei erhalten; erneutes Verarbeiten oder Importieren verschiebt sie nicht.
  - Zu `vorlesung`: `tag:VL05 "deck:Uni::Numerik"` suchen, alle markieren, *In anderen Stapel verschieben* nach `Uni::Numerik::VL05`.
  - Zu `thema`: genauso mit `tag:Thema::Interpolation "deck:Uni::Numerik"` nach `Uni::Numerik::Interpolation`.
  - Alte Decks erst löschen, wenn sie leer sind (sonst löschst du die Karten mit), und die Einsammelreihenfolge anpassen (Einrichtung, Schritt 7).
- **Kosten** (nur bei `backend: api`): pro Anfrage. Die Altklausuren werden gecacht, mehrere PDFs hintereinander sind dadurch günstiger.
- **Port belegt?** AnkiConnect lauscht auf `127.0.0.1:8765`. Blockiert ein anderes Programm den Port, ist Anki „nicht erreichbar“. Dann das andere Programm beenden oder in AnkiConnect und `ankiconnect_url` einen anderen Port eintragen.

## Datenschutz

Deine Folien, Altklausuren, Register, erzeugten Karten und deine `config.yaml` bleiben lokal: `.gitignore` schließt sie aus. Die Folien gehen nur an Claude (über Claude Code bzw. die Anthropic-API), um die Karten zu erzeugen. Lade keine Folien oder Altklausuren in ein öffentliches Repo hoch, die meisten sind urheberrechtlich geschützt.

## Lizenz

MIT, siehe [LICENSE](LICENSE).
