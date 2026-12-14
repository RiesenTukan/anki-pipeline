"""Schnelltest ohne Anki und ohne Claude: python test_pipeline.py"""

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


if __name__ == "__main__":
    test_guess_vl()
    test_build_notes_und_register()
    print("ok")
