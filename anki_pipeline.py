#!/usr/bin/env python3
"""Anki-Pipeline: Vorlesungsfolien -> Anki-Karten, sortiert nach Fach und Thema oder Vorlesung.

Befehle (Details: python anki_pipeline.py <befehl> -h):
  init      Ordner und Anki-Notiztypen anlegen
  run       Neue PDFs aus den inbox-Ordnern verarbeiten
  fehler    Fehlerkarten aus Übungsfehlern erzeugen
  sprache   Standardsprache eines Fachs umstellen (de | en | auto)
  status    Fächer, Themen und offene PDFs anzeigen
"""

import argparse
import base64
import datetime as dt
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pymupdf as fitz  # PyMuPDF
import requests
import yaml

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.yaml"
FAECHER_DIR = ROOT / "faecher"
OUTPUT_DIR = ROOT / "output"

NOTE_BASIC = "Pipeline Basic"
NOTE_CLOZE = "Pipeline Cloze"
MAX_PAGES_PRO_ANFRAGE = 90  # Claude liest PDFs bis 100 Seiten inkl. Bildern
MAX_PAGES_ABO = 10  # Read-Tool von Claude Code liest nur bis 10 Seiten ein PDF am Stück
MAX_ZEICHEN_ALTKLAUSUREN = 120_000

CONFIG_KEYS = (
    "modell",
    "backend",
    "deck_wurzel",
    "ankiconnect_url",
    "karten_pro_vl",
    "faecher",
)
FACH_KEYS = ("name", "sprache", "deck_modus", "rechenanteil", "schwerpunkt")
DECK_MODI = ("thema", "vorlesung")

# --------------------------------------------------------------------------
# Konfiguration & Register
# --------------------------------------------------------------------------


def load_config():
    if not CONFIG_PATH.exists():
        sys.exit(
            "config.yaml fehlt. Kopiere zuerst die Vorlage: cp config.example.yaml config.yaml"
        )
    cfg = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")) or {}
    cfg.setdefault("modell", "claude-sonnet-5-5")
    cfg.setdefault("deck_wurzel", "Uni")
    cfg.setdefault("ankiconnect_url", "http://127.0.0.1:8765")
    cfg.setdefault("karten_pro_vl", "15-30")
    cfg["faecher"] = cfg.get("faecher") or {}
    check_config(cfg)
    return cfg


def check_config(cfg):
    """Tippfehler sofort melden, statt sie zu ignorieren oder später abzustürzen."""
    for key in cfg:
        if key not in CONFIG_KEYS:
            tipp = " Gehört eingerückt unter ein Fach." if key in FACH_KEYS else ""
            sys.exit(
                f"config.yaml: unbekannter Eintrag '{key}'.{tipp} "
                f"Erlaubt: {', '.join(CONFIG_KEYS)}"
            )
    if not isinstance(cfg["faecher"], dict):
        sys.exit("config.yaml: faecher ist falsch aufgebaut (siehe config.example.yaml).")
    for slug, fach in cfg["faecher"].items():
        ort = f"config.yaml, Fach '{slug}'"
        fach = fach if isinstance(fach, dict) else {}
        for key in fach:
            if key not in FACH_KEYS:
                sys.exit(
                    f"{ort}: unbekannter Eintrag '{key}'. Erlaubt: {', '.join(FACH_KEYS)}"
                )
        if not fach.get("name"):
            sys.exit(f"{ort}: 'name' fehlt (Einrückung prüfen).")
        for key, erlaubt in (
            ("deck_modus", DECK_MODI),
            ("sprache", tuple(SPRACH_ANWEISUNG)),
            ("rechenanteil", tuple(RECHENANTEIL)),
        ):
            if key in fach and fach[key] not in erlaubt:
                sys.exit(f"{ort}: {key} ist '{fach[key]}', erlaubt: {' | '.join(erlaubt)}")


def save_config(cfg):
    kopf = "# Anki-Pipeline – Konfiguration (Erklärung in README.md)\n"
    CONFIG_PATH.write_text(
        kopf + yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


def fach_dir(slug):
    return FAECHER_DIR / slug


def load_register(slug):
    p = fach_dir(slug) / "register.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"themen": [], "konzepte": []}


def save_register(slug, reg):
    p = fach_dir(slug) / "register.json"
    p.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")


def update_register(reg, konzepte, vl):
    bekannt = {k["name"].strip().lower() for k in reg["konzepte"]}
    for k in konzepte:
        thema = clean_thema(k["thema"])
        if thema not in reg["themen"]:
            reg["themen"].append(thema)
        if k["name"].strip().lower() not in bekannt:
            reg["konzepte"].append(
                {"name": k["name"].strip(), "thema": thema, "vl": vl, "prio": k["prio"]}
            )
            bekannt.add(k["name"].strip().lower())


def select_faecher(cfg, slug):
    if not cfg["faecher"]:
        sys.exit("Keine Fächer in config.yaml eingetragen.")
    if slug:
        if slug not in cfg["faecher"]:
            sys.exit(
                f"Fach '{slug}' nicht in config.yaml. Vorhanden: {', '.join(cfg['faecher'])}"
            )
        return {slug: cfg["faecher"][slug]}
    return cfg["faecher"]


# --------------------------------------------------------------------------
# Hilfsfunktionen
# --------------------------------------------------------------------------


def clean_thema(name):
    name = re.sub(r"\s+", " ", name.replace("::", " ").strip())
    return name or "Sonstiges"


def tagify(text):
    return re.sub(r"[^\w\-:]+", "_", text.strip()).strip("_")


ERLAUBTE_TAGS = "br|b|i|u|code|pre|ul|ol|li|sub|sup|hr"


def safe_html(text):
    """Claude-Text kann über präparierte PDFs Fremd-HTML enthalten (Prompt-Injection).
    Alles escapen, dann nur attributlose Tags aus der Allowlist zurückholen."""
    text = html.escape(text.replace("\t", " ").strip(), quote=False)
    return re.sub(
        rf"&lt;(/?)({ERLAUBTE_TAGS})\s*/?&gt;", r"<\1\2>", text, flags=re.IGNORECASE
    )


def guess_vl(dateiname):
    """'VL05_Normalisierung.pdf' -> '05', 'lecture-3.pdf' -> '03'."""
    m = re.search(
        r"(?:vl|vorlesung|lecture|lec|kapitel|chapter|v)[\s_\-]*(\d{1,2})",
        dateiname,
        re.IGNORECASE,
    )
    if not m:
        m = re.search(r"(\d{1,2})", dateiname)
    return f"{int(m.group(1)):02d}" if m else None


def split_pdf(path, client):
    """Teilt große PDFs in Stücke; liefert (pdf_bytes, erste_seite, letzte_seite)."""
    max_pages = MAX_PAGES_ABO if client == "abo" else MAX_PAGES_PRO_ANFRAGE
    doc = fitz.open(path)
    teile = []
    for start in range(0, doc.page_count, max_pages):
        ende = min(start + max_pages, doc.page_count) - 1
        teil = fitz.open()
        teil.insert_pdf(doc, from_page=start, to_page=ende)
        teile.append((teil.tobytes(garbage=3, deflate=True), start + 1, ende + 1))
        teil.close()
    doc.close()
    return teile


def altklausuren_text(slug):
    ordner = fach_dir(slug) / "altklausuren"
    texte = []
    for pdf in sorted(ordner.glob("*.pdf")):
        with fitz.open(pdf) as doc:
            texte.append(f"=== {pdf.name} ===\n" + "\n".join(s.get_text() for s in doc))
    for txt in sorted(ordner.glob("*.txt")) + sorted(ordner.glob("*.md")):
        texte.append(f"=== {txt.name} ===\n" + txt.read_text(encoding="utf-8"))
    gesamt = "\n\n".join(texte)
    return gesamt[:MAX_ZEICHEN_ALTKLAUSUREN]


# --------------------------------------------------------------------------
# Prompt & Claude
# --------------------------------------------------------------------------

SPRACH_ANWEISUNG = {
    "de": "Schreibe alle Karten auf Deutsch. Sind die Folien englisch, ergänze bei "
    "Fachbegriffen den englischen Begriff in Klammern, z. B. 'Verklemmung (deadlock)'.",
    "en": "Write all cards in English. If the slides are in German, add the German term in "
    "parentheses for key terms, e.g. 'deadlock (Verklemmung)'.",
    "auto": "Schreibe die Karten in der Sprache der Folien.",
}

RECHENANTEIL = {
    "niedrig": "Rechenaufgaben nur, wenn sie in den Altklausuren vorkommen.",
    "mittel": "Etwa jede fünfte Karte ist eine kleine Rechen- oder Anwendungsaufgabe.",
    "hoch": "Etwa ein Drittel der Karten sind kleine Rechenaufgaben oder "
    "'Welche Methode passt?'-Karten. Rechenkarten zeigen auf der Rückseite den "
    "Lösungsweg in 2–4 Schritten.",
}

SYSTEM_PROMPT = """Du erstellst Anki-Karten zur Klausurvorbereitung für ein Studium.
Du bekommst Vorlesungsfolien (oder Fehlerbeschreibungen aus Übungen) und lieferst das Ergebnis ausschließlich über das Tool karten_speichern.

KEIN VORWISSEN
Ich lerne das Fach ausschließlich mit diesen Karten. Ich habe die Vorlesung nicht gehört, die Folien nicht gelesen und kenne die Fachbegriffe nicht. Vorausgesetzt ist nur, was im REGISTER steht (dazu gibt es schon Karten).
- Jeder Fachbegriff, jede Abkürzung und jedes Symbol, das auf einer Karte vorkommt, ist entweder im Register, wird auf derselben Karte kurz erklärt oder hat eine eigene, frühere Karte in dieser Antwort. Das gilt auch für Begriffe, die die Folien selbst als bekannt voraussetzen (z. B. Grundlagen aus früheren Semestern): dafür Grundbegriffkarten anlegen.
- Reihenfolge der Karten = Lernreihenfolge: erst die Grundbegriffe, dann das, was darauf aufbaut, zuletzt Vergleiche, Anwendungen und Rechenaufgaben. Keine Karte fragt etwas ab, das erst eine spätere Karte einführt.
- Karten sind ohne Folien verständlich: kein "in dieser Vorlesung", "laut Folie", "das obige Beispiel" oder Bezug auf Abbildungen, die ich nicht sehe. Nötigen Kontext in die Frage schreiben.
- Rückseite: zuerst die knappe Antwort, danach bei Bedarf ein bis zwei Sätze Erklärung oder ein kleines Beispiel, damit ich die Antwort verstehe statt sie nur auswendig zu lernen.
- Lücken in den Folien (Stichpunkte, die erst im Vortrag erklärt werden) füllst du mit gesichertem Standardwissen des Fachs. Nur wenn die Bedeutung wirklich vorlesungsspezifisch und nicht erschließbar ist, kommt die Stelle in "unklar".

ABLAUF
1. Konzepte erfassen: alle prüfungsrelevanten Konzepte mit Typ, Thema und Priorität, dazu alle Grundbegriffe, die man zum Verständnis braucht und die nicht im Register stehen.
   - Prio A: kommt in den Altklausuren vor (direkt oder sehr ähnlich)
   - Prio B: zentral für das Verständnis, Grundlage für spätere Inhalte oder nötiger Grundbegriff
   - Prio C: Randdetail, Anekdote, Organisatorisches
   Ohne Altklausuren: A/B nach Gewicht in den Folien (Definitionen, Sätze, Algorithmen, hervorgehobene Kernaussagen).
2. Karten schreiben: nur für Prio A und B, in Lernreihenfolge. Ziel: {karten_pro_vl} Karten pro vollständiger Vorlesung, bei Ausschnitten anteilig; Grundbegriffkarten kommen bei Bedarf dazu.
3. Unklares melden: siehe oben, nur was sich auch mit Fachwissen nicht sicher erklären lässt.

THEMEN
- Jedes Konzept und jede Karte gehört zu genau einem Thema. Themen sind grobe Kapitel des Fachs (6–12 fürs ganze Semester), keine einzelnen Folien.
- Bestehende Themen wortgleich wiederverwenden, wenn sie passen. Neues Thema nur, wenn wirklich ein neues Kapitel beginnt.
- Themennamen: 1–4 Wörter, ohne Nummern, in der Themensprache aus der Anfrage.

KARTENREGELN
- Atomar: eine Karte, ein Fakt, eine eindeutige Antwort. Antwort knapp, Erklärung höchstens zwei Sätze.
- Keine Aufzählungskarten ("Nenne alle ..."), stattdessen einzelne Karten oder Lückentext.
- Formuliere so, wie in der Klausur gefragt wird, nicht wie die Folie es formuliert.
- Mische die Typen: Definition, Warum/Wozu, Vergleich, "Welche Methode passt zu dieser Situation?", Lückentext für Formeln und Algorithmusschritte, kleine Rechenaufgaben mit Lösungsweg.
- {rechenanteil}
- Ist das Register nicht leer: mindestens zwei Karten pro Vorlesung verknüpfen Neues mit Konzepten aus dem Register (typ "Verknuepfung").
- Keine Karte zu einem Konzept, das schon im Register steht, außer als Verknüpfung oder mit klar neuem Aspekt.
- Lückentext (art "cloze"): vorderseite enthält {{{{c1::...}}}}; höchstens 2 Lücken pro Karte. Endet der Inhalt einer Lücke mit }}, setze vor das schließende }}}} ein Leerzeichen.
- Mathematik in MathJax: \\( ... \\) inline, \\[ ... \\] abgesetzt. Niemals $...$.
- HTML erlaubt (<br>, <b>, <code>, <ul>/<li>). Keine Tabulatoren.
- quelle: "VLxx, Folie N" bzw. "VLxx, Folien N–M" mit den echten Foliennummern laut Anfrage.
{schwerpunkt}"""

TYPEN = [
    "Definition",
    "Formel",
    "Algorithmus",
    "Vergleich",
    "Methode",
    "Anwendung",
    "Verknuepfung",
    "Fehler",
    "Sonstiges",
]

TOOL = {
    "name": "karten_speichern",
    "description": "Speichert Konzeptliste, Karten und unklare Stellen.",
    "input_schema": {
        "type": "object",
        "properties": {
            "konzepte": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "thema": {"type": "string"},
                        "typ": {"type": "string", "enum": TYPEN},
                        "prio": {"type": "string", "enum": ["A", "B", "C"]},
                    },
                    "required": ["name", "thema", "typ", "prio"],
                },
            },
            "karten": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "art": {"type": "string", "enum": ["basic", "cloze"]},
                        "thema": {"type": "string"},
                        "typ": {"type": "string", "enum": TYPEN},
                        "prio": {"type": "string", "enum": ["A", "B"]},
                        "vorderseite": {
                            "type": "string",
                            "description": "Frage; bei cloze der Text mit {{c1::...}}",
                        },
                        "rueckseite": {
                            "type": "string",
                            "description": "Antwort; bei cloze Zusatzinfo (darf leer sein)",
                        },
                        "quelle": {"type": "string"},
                    },
                    "required": [
                        "art",
                        "thema",
                        "typ",
                        "prio",
                        "vorderseite",
                        "rueckseite",
                        "quelle",
                    ],
                },
            },
            "unklar": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Folien/Stellen, die ohne Vortrag unklar sind",
            },
        },
        "required": ["konzepte", "karten"],
    },
}


def make_client(cfg):
    if cfg.get("backend") == "abo":
        if not shutil.which("claude"):
            sys.exit(
                "backend: abo braucht Claude Code ('claude' im PATH, eingeloggt mit claude.ai)."
            )
        return "abo"
    try:
        import anthropic
    except ImportError:
        sys.exit("Paket 'anthropic' fehlt: pip install -r requirements.txt")
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("ANTHROPIC_API_KEY ist nicht gesetzt (siehe README).")
    return anthropic.Anthropic()


def build_system(cfg, fach, altklausuren):
    schwerpunkt = fach.get("schwerpunkt") or ""
    system = [
        {
            "type": "text",
            "text": SYSTEM_PROMPT.format(
                karten_pro_vl=cfg["karten_pro_vl"],
                rechenanteil=RECHENANTEIL.get(
                    fach.get("rechenanteil", "mittel"), RECHENANTEIL["mittel"]
                ),
                schwerpunkt=f"\nSCHWERPUNKT DES FACHS\n{schwerpunkt}"
                if schwerpunkt
                else "",
            ),
        }
    ]
    if altklausuren:
        # Altklausuren ändern sich selten -> Prompt-Caching spart Kosten bei mehreren PDFs
        system.append(
            {
                "type": "text",
                "cache_control": {"type": "ephemeral"},
                "text": "ALTKLAUSUREN DIESES FACHS\n" + altklausuren,
            }
        )
    else:
        system.append(
            {"type": "text", "text": "Für dieses Fach liegen keine Altklausuren vor."}
        )
    return system


def kontext_text(fach, reg, vl, lang, themen_lang):
    themen = ", ".join(reg["themen"]) or "(noch keine)"
    register = (
        "\n".join(
            f"- {k['name']} [{k['thema']}, VL{k['vl']}, {k['prio']}]"
            for k in reg["konzepte"]
        )
        or "(leer)"
    )
    themen_sprache = {"de": "Deutsch", "en": "Englisch"}.get(
        themen_lang, "Sprache der Folien"
    )
    return (
        f"Fach: {fach['name']}\nVorlesung: VL{vl}\n"
        f"Kartensprache: {SPRACH_ANWEISUNG[lang]}\n"
        f"Themensprache: {themen_sprache}\n"
        f"Bestehende Themen: {themen}\n\nREGISTER (bereits abgedeckt):\n{register}\n"
    )


def ask_claude_abo(cfg, system, content):
    """Gleiche Anfrage über `claude -p` (Claude Code) -> läuft über das Abo statt API-Credits."""
    with tempfile.TemporaryDirectory() as tmp:
        prompt = []
        for i, block in enumerate(content):
            if block["type"] == "document":
                pdf = Path(tmp) / f"folien_{i}.pdf"
                pdf.write_bytes(base64.b64decode(block["source"]["data"]))
                prompt.append(
                    f"Lies die Folien-PDF {pdf} vollständig mit dem Read-Tool "
                    "(alle Seiten)."
                )
            else:
                prompt.append(block["text"])
        sys_file = Path(tmp) / "system.txt"
        sys_file.write_text(
            "\n\n".join(b["text"] for b in system)
            + "\n\nDas Tool karten_speichern entspricht hier der strukturierten "
            "JSON-Ausgabe.",
            encoding="utf-8",
        )
        # ohne API-Key in der Umgebung nutzt Claude Code den claude.ai-Login (Abo)
        env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
        proc = subprocess.run(
            [
                "claude",
                "-p",
                "--model",
                cfg["modell"],
                "--system-prompt-file",
                str(sys_file),
                "--tools",
                "Read",
                # Read nur im Temp-Ordner: ein präpariertes PDF soll keine anderen
                # Dateien in die Karten schleusen können (alles andere wird abgelehnt)
                "--permission-mode",
                "dontAsk",
                "--allowedTools",
                f"Read(/{tmp}/**)",
                "--add-dir",
                tmp,
                "--setting-sources",
                "",
                "--strict-mcp-config",
                "--no-session-persistence",
                "--output-format",
                "json",
                "--json-schema",
                json.dumps(TOOL["input_schema"]),
            ],
            # über stdin: als Argument sprengt das Register das Windows-Limit (32767 Zeichen)
            input="\n\n".join(prompt),
            capture_output=True,
            encoding="utf-8",
            errors="replace",  # ein defektes Zeichen würde stdin sonst offen und claude hängen lassen
            env=env,
            cwd=tmp,
            timeout=1800,
        )
    try:
        resp = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(
            f"claude -p fehlgeschlagen: {(proc.stderr or proc.stdout)[-500:]}"
        )
    data = resp.get("structured_output")
    if resp.get("is_error") or not data:
        raise RuntimeError(f"claude -p ohne Ergebnis: {str(resp.get('result'))[-500:]}")
    for key in ("konzepte", "karten", "unklar"):
        data.setdefault(key, [])
    return data


def ask_claude(client, cfg, system, content):
    if client == "abo":
        return ask_claude_abo(cfg, system, content)
    resp = client.messages.create(
        model=cfg["modell"],
        max_tokens=16000,
        system=system,
        tools=[TOOL],
        tool_choice={"type": "tool", "name": TOOL["name"]},
        messages=[{"role": "user", "content": content}],
    )
    if resp.stop_reason == "max_tokens":
        print(
            "  ! Antwort wurde abgeschnitten. Tipp: kleinere PDF-Teile oder weniger Karten."
        )
    for block in resp.content:
        if block.type == "tool_use":
            data = block.input
            data.setdefault("konzepte", [])
            data.setdefault("karten", [])
            data.setdefault("unklar", [])
            return data
    raise RuntimeError("Claude hat kein Ergebnis über das Tool geliefert.")


# --------------------------------------------------------------------------
# Notizen bauen, exportieren, an Anki senden
# --------------------------------------------------------------------------


def build_notes(karten, cfg, fach, vl, lang):
    notes = []
    for k in karten:
        thema = clean_thema(k["thema"])
        unterdeck = f"VL{vl}" if fach.get("deck_modus") == "vorlesung" else thema
        deck = f"{cfg['deck_wurzel']}::{fach['name']}::{unterdeck}"
        tags = [
            f"VL{vl}",
            f"Prio::{k['prio']}",
            f"Typ::{k['typ']}",
            f"Sprache::{lang}",
            f"Thema::{tagify(thema)}",
            "pipeline::neu",
        ]
        vorne = safe_html(k["vorderseite"])
        hinten = safe_html(k["rueckseite"])
        quelle = html.escape(k["quelle"].replace("\t", " ").strip())
        if k["art"] == "cloze":
            if "{{c" not in vorne:
                print(f"  ! Lückentext ohne Lücke übersprungen: {vorne[:60]}")
                continue
            notes.append(
                {
                    "deckName": deck,
                    "modelName": NOTE_CLOZE,
                    "tags": tags,
                    "fields": {"Text": vorne, "Extra": hinten, "Quelle": quelle},
                }
            )
        else:
            notes.append(
                {
                    "deckName": deck,
                    "modelName": NOTE_BASIC,
                    "tags": tags,
                    "fields": {"Front": vorne, "Back": hinten, "Quelle": quelle},
                }
            )
    return notes


def write_tsv(notes, slug, vl, lang):
    """Backup und Alternative zu AnkiConnect: Datei -> Importieren in Anki."""
    ordner = OUTPUT_DIR / slug
    ordner.mkdir(parents=True, exist_ok=True)
    stempel = dt.datetime.now().strftime("%Y%m%d-%H%M")
    pfad = ordner / f"VL{vl}_{lang}_{stempel}.txt"
    zeilen = [
        "#separator:tab",
        "#html:true",
        "#notetype column:1",
        "#deck column:2",
        "#tags column:6",
    ]
    for n in notes:
        felder = list(n["fields"].values())
        felder = [f.replace("\n", "<br>") for f in felder]
        zeilen.append(
            "\t".join([n["modelName"], n["deckName"], *felder, " ".join(n["tags"])])
        )
    pfad.write_text("\n".join(zeilen) + "\n", encoding="utf-8")
    return pfad


class Anki:
    def __init__(self, url):
        self.url = url

    def __call__(self, action, **params):
        r = requests.post(
            self.url,
            json={"action": action, "version": 6, "params": params},
            timeout=60,
        )
        r.raise_for_status()
        antwort = r.json()
        if antwort.get("error"):
            raise RuntimeError(f"AnkiConnect ({action}): {antwort['error']}")
        return antwort["result"]

    def erreichbar(self):
        try:
            self("version")
            return True
        except Exception:
            return False


CSS = """.card { font-family: -apple-system, "Segoe UI", Roboto, sans-serif; font-size: 20px;
  text-align: left; color: #1a1a1a; background: #fff; max-width: 720px; margin: 0 auto;
  padding: 12px; line-height: 1.45; }
.nightMode .card, .card.nightMode { color: #e8e8e8; background: #1e1e1e; }
.quelle { margin-top: 18px; font-size: 13px; color: #888; }
.cloze { font-weight: bold; color: #0a64c8; }
.nightMode .cloze { color: #6fb6ff; }
code { font-size: 0.9em; padding: 1px 4px; border-radius: 3px; background: rgba(127,127,127,.15); }
"""

QUELLE_HTML = '{{#Quelle}}<div class="quelle">{{Quelle}}</div>{{/Quelle}}'


def ensure_models(anki):
    vorhanden = set(anki("modelNames"))
    if NOTE_BASIC not in vorhanden:
        anki(
            "createModel",
            modelName=NOTE_BASIC,
            inOrderFields=["Front", "Back", "Quelle"],
            css=CSS,
            isCloze=False,
            cardTemplates=[
                {
                    "Name": "Karte 1",
                    "Front": "{{Front}}",
                    "Back": '{{FrontSide}}<hr id="answer">{{Back}}' + QUELLE_HTML,
                }
            ],
        )
        print(f"  Notiztyp '{NOTE_BASIC}' angelegt")
    if NOTE_CLOZE not in vorhanden:
        anki(
            "createModel",
            modelName=NOTE_CLOZE,
            inOrderFields=["Text", "Extra", "Quelle"],
            css=CSS,
            isCloze=True,
            cardTemplates=[
                {
                    "Name": "Lückentext",
                    "Front": "{{cloze:Text}}",
                    "Back": "{{cloze:Text}}{{#Extra}}<br><br>{{Extra}}{{/Extra}}"
                    + QUELLE_HTML,
                }
            ],
        )
        print(f"  Notiztyp '{NOTE_CLOZE}' angelegt")


def push_notes(anki, notes):
    if not notes:
        return 0, 0
    ensure_models(anki)
    for deck in sorted({n["deckName"] for n in notes}):
        anki("createDeck", deck=deck)
    for n in notes:
        n["options"] = {"allowDuplicate": False, "duplicateScope": "collection"}
    moeglich = anki("canAddNotes", notes=notes)
    neu = [n for n, ok in zip(notes, moeglich) if ok]
    if neu:
        anki("addNotes", notes=neu)
    return len(neu), len(notes) - len(neu)


# --------------------------------------------------------------------------
# Befehle
# --------------------------------------------------------------------------


def sprachen(fach, override):
    fach_lang = fach.get("sprache", "de")
    lang = override or fach_lang
    themen_lang = fach_lang if fach_lang in ("de", "en") else lang
    return lang, themen_lang


def ausgabe(data, notes_n, hinzu, doppelt, tsv):
    themen = sorted({clean_thema(k["thema"]) for k in data["karten"]})
    c_konzepte = [k["name"] for k in data["konzepte"] if k["prio"] == "C"]
    print(f"  Karten: {notes_n}  |  Themen: {', '.join(themen) or '-'}")
    if hinzu is not None:
        print(f"  In Anki: {hinzu} neu, {doppelt} Duplikate übersprungen")
    print(f"  TSV: {tsv.relative_to(ROOT)}")
    if c_konzepte:
        print(
            f"  Prio C (ohne Karte): {', '.join(c_konzepte[:12])}"
            + (" ..." if len(c_konzepte) > 12 else "")
        )
    for u in data["unklar"]:
        print(f"  ? Unklar: {u}")


def verarbeiten(client, anki, cfg, slug, fach, pdf, vl, lang, themen_lang, verschieben):
    print(f"\n[{fach['name']}] {pdf.name} -> VL{vl} ({lang}, Decks: {fach.get('deck_modus', 'thema')})")
    reg = load_register(slug)
    system = build_system(cfg, fach, altklausuren_text(slug))
    alle_karten, alle_konzepte, unklar = [], [], []
    teile = split_pdf(pdf, client)
    for pdf_bytes, von, bis in teile:
        if len(teile) > 1:
            print(f"  Teil: Folien {von}–{bis}")
        hinweis = (
            f"Dieses PDF ist ein Ausschnitt: Folien {von}–{bis} von {teile[-1][2]}. "
            f"Seite 1 des PDFs ist Folie {von}, auch wenn "
            "auf den Folien andere Nummern aufgedruckt sind."
            if len(teile) > 1
            else "Seite N des PDFs ist Folie N, auch wenn andere Nummern aufgedruckt sind."
        )
        content = [
            {
                "type": "document",
                "source": {
                    "type": "base64",
                    "media_type": "application/pdf",
                    "data": base64.b64encode(pdf_bytes).decode(),
                },
            },
            {
                "type": "text",
                "text": kontext_text(fach, reg, vl, lang, themen_lang)
                + f"\n{hinweis}\nErstelle Konzeptliste und Karten.",
            },
        ]
        data = ask_claude(client, cfg, system, content)
        update_register(
            reg, data["konzepte"], vl
        )  # nächster Teil kennt die Konzepte schon
        alle_karten += data["karten"]
        alle_konzepte += data["konzepte"]
        unklar += data["unklar"]

    gesamt = {"karten": alle_karten, "konzepte": alle_konzepte, "unklar": unklar}
    notes = build_notes(alle_karten, cfg, fach, vl, lang)
    tsv = write_tsv(notes, slug, vl, lang)
    hinzu = doppelt = None
    if anki:
        hinzu, doppelt = push_notes(anki, notes)
    save_register(slug, reg)
    if verschieben:
        ziel = fach_dir(slug) / "processed" / pdf.name
        ziel.parent.mkdir(exist_ok=True)
        shutil.move(str(pdf), ziel)
    ausgabe(gesamt, len(notes), hinzu, doppelt, tsv)


def anki_oder_none(cfg, nur_tsv):
    if nur_tsv:
        return None
    anki = Anki(cfg["ankiconnect_url"])
    if not anki.erreichbar():
        print(
            "! Anki/AnkiConnect nicht erreichbar – es wird nur die TSV-Datei geschrieben."
        )
        return None
    return anki


def cmd_init(args):
    cfg = load_config()
    for slug, fach in cfg["faecher"].items():
        for unter in ("inbox", "processed", "altklausuren"):
            (fach_dir(slug) / unter).mkdir(parents=True, exist_ok=True)
        if not (fach_dir(slug) / "register.json").exists():
            save_register(slug, {"themen": [], "konzepte": []})
        print(
            f"Ordner bereit: faecher/{slug}/  ({fach['name']}, Sprache: {fach.get('sprache', 'de')})"
        )
    anki = Anki(cfg["ankiconnect_url"])
    if anki.erreichbar():
        ensure_models(anki)
        for fach in cfg["faecher"].values():
            anki("createDeck", deck=f"{cfg['deck_wurzel']}::{fach['name']}")
        print("Anki: Notiztypen und Decks bereit.")
    else:
        print(
            "Anki nicht erreichbar. Starte Anki mit AnkiConnect und führe 'init' erneut aus."
        )


def cmd_run(args):
    cfg = load_config()
    faecher = select_faecher(cfg, args.fach)
    if args.datei and not args.fach:
        sys.exit("Mit --datei bitte auch --fach angeben.")
    client = make_client(cfg)
    anki = anki_oder_none(cfg, args.nur_tsv)
    gefunden = False
    for slug, fach in faecher.items():
        lang, themen_lang = sprachen(fach, args.lang)
        if args.datei:
            pdfs, verschieben = [Path(args.datei)], False
        else:
            # nach VL-Nummer: spätere Vorlesungen bauen auf dem Register der früheren auf
            pdfs = sorted(
                (fach_dir(slug) / "inbox").glob("*.pdf"),
                key=lambda p: (guess_vl(p.name) or "", p.name),
            )
            verschieben = True
        for pdf in pdfs:
            gefunden = True
            vl = f"{int(args.vl):02d}" if args.vl else guess_vl(pdf.name)
            if not vl:
                print(
                    f"! Keine VL-Nummer in '{pdf.name}' gefunden. Umbenennen (z. B. VL05_...) "
                    f"oder --vl angeben."
                )
                continue
            try:
                verarbeiten(
                    client,
                    anki,
                    cfg,
                    slug,
                    fach,
                    pdf,
                    vl,
                    lang,
                    themen_lang,
                    verschieben,
                )
            except Exception as e:  # ein kaputtes PDF soll den Rest nicht blockieren
                print(f"! Fehler bei {pdf.name}: {e}")
    if not gefunden:
        print("Keine neuen PDFs in den inbox-Ordnern.")


def cmd_fehler(args):
    cfg = load_config()
    fach = select_faecher(cfg, args.fach)[args.fach]
    text = args.datei.read_text(encoding="utf-8") if args.datei else " ".join(args.text)
    if not text.strip():
        sys.exit("Bitte Fehlerbeschreibung als Text oder mit --datei angeben.")
    vl = f"{int(args.vl):02d}"
    lang, themen_lang = sprachen(fach, args.lang)
    client = make_client(cfg)
    anki = anki_oder_none(cfg, args.nur_tsv)
    reg = load_register(args.fach)
    system = build_system(cfg, fach, altklausuren_text(args.fach))
    content = [
        {
            "type": "text",
            "text": kontext_text(fach, reg, vl, lang, themen_lang)
            + "\nMODUS: Fehlerkarten. Unten stehen Fehler und Stolpersteine aus meinen "
            "Übungen. Erzeuge pro Fehler 1–3 Karten, die genau den Denkfehler adressieren "
            "(typ 'Fehler', prio 'A', quelle 'Übung VL" + vl + "'). "
            "konzepte darf leer bleiben.\n\nFEHLER:\n" + text,
        }
    ]
    print(f"\n[{fach['name']}] Fehlerkarten VL{vl} ({lang}, Decks: {fach.get('deck_modus', 'thema')})")
    data = ask_claude(client, cfg, system, content)
    notes = build_notes(data["karten"], cfg, fach, vl, lang)
    for n in notes:
        n["tags"].append(f"Fehler::VL{vl}")
    tsv = write_tsv(notes, args.fach, f"{vl}-fehler", lang)
    hinzu = doppelt = None
    if anki:
        hinzu, doppelt = push_notes(anki, notes)
    update_register(reg, data["konzepte"], vl)
    save_register(args.fach, reg)
    ausgabe(data, len(notes), hinzu, doppelt, tsv)


def cmd_sprache(args):
    cfg = load_config()
    select_faecher(cfg, args.fach)
    cfg["faecher"][args.fach]["sprache"] = args.sprache
    save_config(cfg)
    print(
        f"{cfg['faecher'][args.fach]['name']}: Standardsprache ist jetzt '{args.sprache}'."
    )


def cmd_status(args):
    cfg = load_config()
    for slug, fach in cfg["faecher"].items():
        reg = load_register(slug)
        inbox = len(list((fach_dir(slug) / "inbox").glob("*.pdf")))
        alt = len(list((fach_dir(slug) / "altklausuren").glob("*")))
        print(
            f"\n{fach['name']} ({slug})  Sprache: {fach.get('sprache', 'de')}  "
            f"|  Inbox: {inbox} PDF  |  Altklausuren: {alt} Dateien"
        )
        for thema in reg["themen"]:
            ks = [k for k in reg["konzepte"] if k["thema"] == thema]
            vls = sorted({k["vl"] for k in ks})
            print(f"  - {thema}: {len(ks)} Konzepte (VL {', '.join(vls)})")
        if not reg["themen"]:
            print("  (noch keine Themen)")


def main():
    p = argparse.ArgumentParser(description="Vorlesungsfolien -> Anki-Karten")
    sub = p.add_subparsers(dest="befehl", required=True)

    s = sub.add_parser("init", help="Ordner und Anki-Notiztypen anlegen")
    s.set_defaults(func=cmd_init)

    s = sub.add_parser("run", help="Neue PDFs aus den inbox-Ordnern verarbeiten")
    s.add_argument("--fach", help="nur dieses Fach (Kürzel aus config.yaml)")
    s.add_argument(
        "--lang", choices=["de", "en", "auto"], help="Sprache nur für diesen Lauf"
    )
    s.add_argument("--vl", help="VL-Nummer erzwingen (sonst aus Dateiname)")
    s.add_argument("--datei", help="bestimmtes PDF verarbeiten (wird nicht verschoben)")
    s.add_argument(
        "--nur-tsv", action="store_true", help="nicht an Anki senden, nur TSV"
    )
    s.set_defaults(func=cmd_run)

    s = sub.add_parser("fehler", help="Fehlerkarten aus Übungsfehlern")
    s.add_argument("--fach", required=True)
    s.add_argument("--vl", required=True)
    s.add_argument("--lang", choices=["de", "en", "auto"])
    s.add_argument("--datei", type=Path, help="Textdatei mit Fehlerbeschreibungen")
    s.add_argument("--nur-tsv", action="store_true")
    s.add_argument("text", nargs="*", help="Fehlerbeschreibung")
    s.set_defaults(func=cmd_fehler)

    s = sub.add_parser("sprache", help="Standardsprache eines Fachs ändern")
    s.add_argument("fach")
    s.add_argument("sprache", choices=["de", "en", "auto"])
    s.set_defaults(func=cmd_sprache)

    s = sub.add_parser("status", help="Fächer, Themen, offene PDFs")
    s.set_defaults(func=cmd_status)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
