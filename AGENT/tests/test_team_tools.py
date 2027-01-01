"""submit_for_review <-> Auftragsbuch-Verknuepfung.

Beobachtet 07.09.2026: auftrag_id war rein optional und wurde fast immer
vergessen - von 38 an einem Tag abgenommenen Vorlagen waren nur 9 ueberhaupt
mit einem Auftrag verknuepft. Die 44 offenen Auftraege blieben trotzdem
offen, obwohl ihre Arbeit laengst abgenommen war ("all reviews wasnt related
to the open jobs"). Gleiches Prinzip wie die bereits bestehende Absicherung
fuer 'ueberarbeitet' (vergessene/erfundene Revisions-ID): fehlt oder passt
auftrag_id nicht, wird automatisch der aelteste eigene offene Auftrag
verknuepft.
"""

from __future__ import annotations

from unittest.mock import Mock

from core.tool_registry import Tool, ToolRegistry
from services.auftraege import Auftragsbuch
from services.team import SubAgentService
from services.team_tools import ToolFactory


def _service(tmp_path):
    registry = ToolRegistry()
    registry.register(Tool("noop", "d", lambda: "ok", {"type": "object", "properties": {}}))
    svc = SubAgentService(registry, Mock())
    svc.path = tmp_path / "agents.json"
    svc.create("Tester", "Rolle.", ["noop"])
    return svc


def test_ohne_auftrag_id_wird_der_einzige_offene_auftrag_verknuepft(tmp_path):
    svc = _service(tmp_path)
    spec = svc.get("tester")
    buch = Auftragsbuch()
    einziger = buch.erteilen("tester", "Einziger Auftrag")

    tool = ToolFactory(svc).review_tool(spec)
    tool.func(art="dokument", titel="Testbeitrag", inhalt="x" * 320)

    assert buch.holen(einziger["id"])["status"] == "vorgelegt"


def test_ohne_auftrag_id_wird_bei_mehreren_kandidaten_nicht_geraten(tmp_path):
    """Beobachtet 07.09.2026: Mike hatte 27 gleichzeitig offene Auftraege -
    'der aelteste' war fast immer der FALSCHE und wurde durch einen voellig
    unabhaengigen neuen Post ueberschrieben (der seit Tagen laufende
    'Angebotsuebergabe im Handwerk'-Beitrag ging so verloren). Bei mehr als
    einem Kandidaten wird darum nicht mehr geraten - beide bleiben
    unangetastet, bis eine Vorlage sie eindeutig per auftrag_id benennt."""
    svc = _service(tmp_path)
    spec = svc.get("tester")
    buch = Auftragsbuch()
    erster = buch.erteilen("tester", "Erster Auftrag")
    zweiter = buch.erteilen("tester", "Zweiter Auftrag")

    tool = ToolFactory(svc).review_tool(spec)
    tool.func(art="dokument", titel="Testbeitrag", inhalt="x" * 320)

    assert buch.holen(erster["id"])["status"] == "offen"
    assert buch.holen(zweiter["id"])["status"] == "offen"


def test_erfundene_auftrag_id_faellt_auf_eigenen_offenen_auftrag_zurueck(tmp_path):
    svc = _service(tmp_path)
    spec = svc.get("tester")
    buch = Auftragsbuch()
    richtiger = buch.erteilen("tester", "Richtiger Auftrag")

    tool = ToolFactory(svc).review_tool(spec)
    tool.func(art="dokument", titel="Testbeitrag", inhalt="x" * 320, auftrag_id="erfunden-123")

    assert buch.holen(richtiger["id"])["status"] == "vorgelegt"


def test_ohne_offenen_auftrag_bleibt_die_vorlage_trotzdem_moeglich(tmp_path):
    svc = _service(tmp_path)
    spec = svc.get("tester")

    tool = ToolFactory(svc).review_tool(spec)
    ergebnis = tool.func(art="dokument", titel="Testbeitrag", inhalt="x" * 320)
    assert ergebnis.get("id")


def test_von_write_copy_gelieferter_text_traegt_verfasst_von_beim_einreichen(tmp_path, monkeypatch):
    """write_copy (Heinz/redakteur) liefert nur den fertigen Text zurueck -
    submit_for_review trug danach IMMER den Auftraggeber als 'agent' ein, nie
    Heinz selbst, egal wie oft er der tatsaechliche Autor war. Eine
    Rueckweisung/ein Lob am Text erreichte ihn so strukturell nie. Die
    Textabgleich-Bruecke in ToolFactory (13.09.2026) soll das aufloesen -
    beide Werkzeuge muessen dafuer von DERSELBEN ToolFactory-Instanz kommen."""
    heinz_text = ("Ein von Heinz geschriebener Text. " * 6).strip()  # > 150 Zeichen (MINDESTLAENGE['post'])
    svc = _service(tmp_path)
    spec = svc.get("tester")
    monkeypatch.setattr(svc, "run", lambda *a, **k: {"answer": heinz_text, "status": "abgeschlossen"})

    fabrik = ToolFactory(svc)
    text = fabrik.text_tool(spec).func(
        auftrag="Kurzer Post", lead="Firma X", branche="Pflege", taetigkeit="ambulante Pflege")
    assert text == heinz_text

    ergebnis = fabrik.review_tool(spec).func(art="post", titel="Testpost", inhalt=text)

    from services.review import ReviewQueue
    zeile = ReviewQueue().zeigen(ergebnis["id"])
    assert zeile["verfasst_von"] == svc.REDAKTEUR
    assert zeile["agent"] == spec["name"]  # wer eingereicht hat, bleibt unveraendert


def test_selbst_geschriebener_text_bekommt_kein_verfasst_von(tmp_path):
    """Ohne write_copy im Spiel ist der Einreichende auch der Autor -
    verfasst_von muss dann leer bleiben, nicht faelschlich auf irgendeinen
    frueher gecachten Redakteur-Text anschlagen."""
    svc = _service(tmp_path)
    spec = svc.get("tester")

    tool = ToolFactory(svc).review_tool(spec)
    ergebnis = tool.func(art="dokument", titel="Selbst geschrieben", inhalt="x" * 320)

    from services.review import ReviewQueue
    assert ReviewQueue().zeigen(ergebnis["id"])["verfasst_von"] == ""


def test_hinweisen_loest_vornamen_auf_agentenschluessel_auf(tmp_path):
    """Rollentexte nennen Kollegen ueberall beim Vornamen ('Heike/designer'),
    Modelle sprechen sie darum auch bei inform_colleague-Aufrufen so an,
    obwohl das Werkzeug den Mitarbeiter-Schluessel braucht. Beobachtet
    07.09.2026: inform_colleague('heike', ...) schlug fehl, obwohl 'designer'
    eindeutig gemeint war."""
    svc = _service(tmp_path)
    svc.create("Designer", "Rolle.", ["noop"], person="Heike")
    absender = svc.get("tester")

    tool = ToolFactory(svc).hinweis_tool(absender)
    ergebnis = tool.func(kollege="heike", hinweis="x" * 25)

    assert ergebnis["zugestellt"] is True
    assert ergebnis["an"] == "Heike"
    notizen = svc.notes("designer")
    assert any("Hinweis von Tester" in n.get("note", "") for n in notizen)


def test_zum_auftrag_gehoerige_revision_hat_vorrang_vor_gleicher_art(tmp_path):
    """Vor dem Fix (07.09.2026) landete jede Vorlage derselben Art desselben
    Mitarbeiters in der erstbesten offenen Revision - unabhaengig vom Inhalt.
    Ein Beitragstext geriet so in eine voellig unabhaengige, mehrere Runden
    alte Onepager-Revision, nur weil beide 'dokument' waren. Der konkret
    verknuepfte Auftrag muss Vorrang vor einer blossen Art-Uebereinstimmung
    haben."""
    from services.database import connection
    from services.review import ReviewQueue

    svc = _service(tmp_path)
    spec = svc.get("tester")
    buch = Auftragsbuch()
    ReviewQueue()  # legt die Tabelle an

    a_egal = buch.erteilen("tester", "Unabhaengiger Auftrag")
    a_ziel = buch.erteilen("tester", "Zielauftrag")

    with connection() as db:
        db.execute(
            "INSERT INTO reviews(id, created_at, agent, art, titel, quelle, inhalt, status, runde) "
            "VALUES('rev_egal','2026-09-01T00:00:00',?,'dokument','Unabhaengig','tester','x','revision',2)",
            (spec["name"],))
        db.execute(
            "INSERT INTO reviews(id, created_at, agent, art, titel, quelle, inhalt, status, runde) "
            "VALUES('rev_ziel','2026-09-02T00:00:00',?,'dokument','Ziel','tester','x','revision',2)",
            (spec["name"],))
    buch.verknuepfen(a_ziel["id"], "rev_ziel")

    tool = ToolFactory(svc).review_tool(spec)
    tool.func(art="dokument", titel="Ueberarbeiteter Zieltext", inhalt="x" * 320,
             auftrag_id=a_ziel["id"])

    with connection() as db:
        ziel = dict(db.execute("SELECT status, runde FROM reviews WHERE id='rev_ziel'").fetchone())
        egal = dict(db.execute("SELECT status, runde FROM reviews WHERE id='rev_egal'").fetchone())
    assert ziel["status"] == "pruefung" and ziel["runde"] == 3
    assert egal["status"] == "revision" and egal["runde"] == 2  # unangetastet
    assert buch.holen(a_ziel["id"])["status"] == "vorgelegt"
    assert buch.holen(a_egal["id"])["status"] == "offen"  # unangetastet


def test_unabhaengige_neue_vorlage_ueberschreibt_keine_offene_revision_gleicher_art(tmp_path):
    """Beobachtet 07.09.2026 (zweiter Fall derselben Bugklasse): Stefans
    wiederkehrender Markenfuehrungs-Bericht ueberschrieb einen echten,
    laufenden Artikelentwurf - beide 'dokument', kein Auftrag, kein
    ueberarbeitet, keine Titel-Uebereinstimmung. Ohne einen der drei
    praezisen Anker (Auftrag/ueberarbeitet/exakter Titel) MUSS eine neue
    Zeile entstehen statt eine bestehende zu kapern."""
    from services.database import connection
    from services.review import ReviewQueue

    svc = _service(tmp_path)
    spec = svc.get("tester")
    ReviewQueue()

    with connection() as db:
        db.execute(
            "INSERT INTO reviews(id, created_at, agent, art, titel, quelle, inhalt, status, runde) "
            "VALUES('rev_artikel','2026-09-01T00:00:00',?,'dokument','KI-Einführung für KMUs','tester','x','revision',10)",
            (spec["name"],))

    tool = ToolFactory(svc).review_tool(spec)
    ergebnis = tool.func(art="dokument", titel="Prüfung der Markenführung", inhalt="y" * 320)

    assert ergebnis["id"] != "rev_artikel"
    with connection() as db:
        artikel = dict(db.execute("SELECT titel, status, runde FROM reviews WHERE id='rev_artikel'").fetchone())
    assert artikel == {"titel": "KI-Einführung für KMUs", "status": "revision", "runde": 10}  # unangetastet
