"""Schnelltest ohne Anki und ohne Claude: python test_pipeline.py"""

import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

import anki_pipeline as ap


def test_guess_vl():
    assert ap.guess_vl("VL05_Normalisierung.pdf") == "05"
    assert ap.guess_vl("lecture-3.pdf") == "03"
    assert ap.guess_vl("ohne_nummer.pdf") is None


def test_build_notes_und_register():
    cfg = {"deck_wurzel": "Uni"}
    fach = {"name": "Numerik"}
    karten = [
        {"art": "basic", "thema": "ODE::Löser", "typ": "Definition", "prio": "A",
         "vorderseite": "Was ist\tRK4?", "rueckseite": "Ein Verfahren", "quelle": "VL05, Folie 3"},
        {"art": "cloze", "thema": "ODE", "typ": "Formel", "prio": "B",
         "vorderseite": "ohne Lücke", "rueckseite": "", "quelle": "VL05"},
    ]
    notes = ap.build_notes(karten, cfg, fach, "05", "de")
    assert len(notes) == 1  # Cloze ohne Lücke wird übersprungen
    assert notes[0]["deckName"] == "Uni::Numerik::ODE Löser"
    assert "\t" not in notes[0]["fields"]["Front"]
    assert "Prio::A" in notes[0]["tags"]

    reg = {"themen": [], "konzepte": []}
    ap.update_register(reg, [{"name": "RK4", "thema": "ODE", "prio": "A"}] * 2, "05")
    assert reg == {"themen": ["ODE"], "konzepte": [{"name": "RK4", "thema": "ODE", "vl": "05", "prio": "A"}]}


def test_kontext_zeigt_alle_konzepte():
    # sonst erstellt Claude zu alten Konzepten erneut Karten
    reg = {"themen": ["T"], "konzepte": [
        {"name": f"K{i}", "thema": "T", "vl": "01", "prio": "A"} for i in range(1000)
    ]}
    text = ap.kontext_text({"name": "Numerik"}, reg, "02", "de", "de")
    assert all(f"- K{i} [" in text for i in range(1000))


def test_safe_html():
    assert ap.safe_html("a<br>b <b>fett</b> <BR/>") == "a<br>b <b>fett</b> <BR>"
    assert ap.safe_html('<img src=x onerror="alert(1)">') == '&lt;img src=x onerror="alert(1)"&gt;'
    assert ap.safe_html("<script>x</script>") == "&lt;script&gt;x&lt;/script&gt;"
    assert ap.safe_html('<b onclick="x">') == '&lt;b onclick="x"&gt;'
    assert ap.safe_html("{{c1::\\( a < b \\)}}") == "{{c1::\\( a &lt; b \\)}}"


def test_abo_antwort_ist_utf8():
    # Windows liest Prozessausgaben sonst als cp1252: "Antikörper" -> "AntikÃ¶rper"
    code = (
        "import sys; sys.stdout.buffer.write("
        "'{\"structured_output\": {\"unklar\": [\"Antikörper\"]}}'.encode('utf-8'))"
    )
    echt = subprocess.run
    with mock.patch.object(
        ap.subprocess, "run", lambda cmd, **kw: echt([sys.executable, "-c", code], **kw)
    ):
        data = ap.ask_claude_abo({"modell": "x"}, [], [])
    assert data["unklar"] == ["Antikörper"]


def test_abo_langer_prompt():
    # Windows erlaubt höchstens 32767 Zeichen pro Befehl (WinError 206), das Register wächst
    code = (
        "import sys, json; t = sys.stdin.buffer.read().decode('utf-8'); "
        "print(json.dumps({'structured_output': {'unklar': [t]}}))"
    )
    text = "Hämoglobin " * 5000 + "\ud83d"  # halbes Emoji: darf nicht hängen
    echt = subprocess.run
    with mock.patch.object(
        ap.subprocess,
        "run",
        lambda cmd, **kw: echt([sys.executable, "-c", code, *cmd[1:]], **kw),
    ):
        data = ap.ask_claude_abo({"modell": "x"}, [], [{"type": "text", "text": text}])
    assert data["unklar"] == [text.replace("\ud83d", "?")]


def test_split_pdf_abo_liest_alle_folien():
    with tempfile.TemporaryDirectory() as tmp:
        pfad = Path(tmp) / "VL08.pdf"
        with ap.fitz.open() as doc:
            for _ in range(48):
                doc.new_page()
            doc.save(pfad)
        abo = [(von, bis) for _, von, bis in ap.split_pdf(pfad, "abo")]
        api = [(von, bis) for _, von, bis in ap.split_pdf(pfad, object())]
    assert abo == [(1, 10), (11, 20), (21, 30), (31, 40), (41, 48)]
    assert api == [(1, 48)]


if __name__ == "__main__":
    test_split_pdf_abo_liest_alle_folien()
    test_abo_antwort_ist_utf8()
    test_abo_langer_prompt()
    test_safe_html()
    test_guess_vl()
    test_build_notes_und_register()
    test_kontext_zeigt_alle_konzepte()
    print("ok")
