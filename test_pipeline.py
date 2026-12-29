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


def test_deck_modus():
    cfg = {"deck_wurzel": "Uni"}
    karten = [
        {"art": "basic", "thema": t, "typ": "Definition", "prio": "A",
         "vorderseite": f"Frage {i}", "rueckseite": "x", "quelle": "VL05"}
        for i, t in enumerate(["ODE", "Fehler", "ODE"])
    ]

    def decks(**extra):
        return ap.build_notes(karten, cfg, {"name": "Numerik", **extra}, "05", "de")

    themen = ["Uni::Numerik::ODE", "Uni::Numerik::Fehler", "Uni::Numerik::ODE"]
    assert [n["deckName"] for n in decks()] == themen
    assert [n["deckName"] for n in decks(deck_modus="thema")] == themen
    notes = decks(deck_modus="vorlesung")
    assert [n["deckName"] for n in notes] == ["Uni::Numerik::VL05"] * 3
    assert [n["fields"]["Front"] for n in notes] == ["Frage 0", "Frage 1", "Frage 2"]
    assert "Thema::Fehler" in notes[1]["tags"]


def config_laden(text):
    with tempfile.TemporaryDirectory() as tmp:
        pfad = Path(tmp) / "config.yaml"
        pfad.write_text(text, encoding="utf-8")
        with mock.patch.object(ap, "CONFIG_PATH", pfad):
            return ap.load_config()


def test_config_gueltig():
    cfg = config_laden(
        "faecher:\n  a:\n    name: A\n    deck_modus: vorlesung\n"
        "  b:\n    name: B\n    schwerpunkt:\n"
    )
    assert cfg["faecher"]["a"]["deck_modus"] == "vorlesung"
    assert "deck_modus" not in cfg["faecher"]["b"]  # Standard: thema
    assert config_laden("faecher:\n")["faecher"] == {}
    # Vorlage und erlaubte Schlüssel dürfen nicht auseinanderlaufen
    config_laden((ap.ROOT / "config.example.yaml").read_text(encoding="utf-8"))


def test_config_tippfehler():
    faelle = {
        "deck_wurzl: Uni": "deck_wurzl",
        "deck_modus: vorlesung": "unter ein Fach",
        "faecher:\n  num:\n    bc: Numerik": "'bc'",
        "faecher:\n  num:\n    sprache: de": "'name' fehlt",
        "faecher:\n  num:": "'name' fehlt",
        "faecher:\n  num: Numerik": "'name' fehlt",
        "faecher:\n  - num": "faecher",
        "faecher:\n  num:\n    name: B\n    deck_mode: vorlesung": "'deck_mode'",
        "faecher:\n  num:\n    name: B\n    deck_modus: Vorlesung": "'Vorlesung'",
        "faecher:\n  num:\n    name: B\n    deck_modus:": "thema | vorlesung",
        "faecher:\n  num:\n    name: B\n    sprache: Deutsch": "'Deutsch'",
        "faecher:\n  num:\n    name: B\n    rechenanteil: hohc": "'hohc'",
    }
    for text, erwartet in faelle.items():
        try:
            config_laden(text)
        except SystemExit as e:
            assert erwartet in str(e), (text, str(e))
        else:
            raise AssertionError(f"nicht erkannt: {text}")


def test_run_sortiert_nach_vl_nummer():
    with tempfile.TemporaryDirectory() as tmp:
        inbox = Path(tmp) / "a" / "inbox"
        inbox.mkdir(parents=True)
        for n in (1, 2, 10):
            (inbox / f"lecture-{n}.pdf").touch()
        (inbox / "ohne.pdf").touch()  # wird übersprungen, blockiert den Rest nicht
        cfg = {"faecher": {"a": {"name": "A"}}}
        args = mock.Mock(fach=None, datei=None, vl=None, lang=None, nur_tsv=True)
        with (
            mock.patch.multiple(
                ap, FAECHER_DIR=Path(tmp), load_config=lambda: cfg, make_client=mock.Mock()
            ),
            mock.patch.object(ap, "verarbeiten") as verarbeiten,
        ):
            ap.cmd_run(args)
    assert [a.args[6] for a in verarbeiten.call_args_list] == ["01", "02", "10"]


if __name__ == "__main__":
    test_deck_modus()
    test_config_gueltig()
    test_config_tippfehler()
    test_run_sortiert_nach_vl_nummer()
    test_split_pdf_abo_liest_alle_folien()
    test_abo_antwort_ist_utf8()
    test_abo_langer_prompt()
    test_safe_html()
    test_guess_vl()
    test_build_notes_und_register()
    test_kontext_zeigt_alle_konzepte()
    print("ok")
