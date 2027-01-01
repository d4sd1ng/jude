"""ReviewQueue: entschieden_von unterscheidet, WER eine Entscheidung traf.

Beobachtet 07.09.2026: status='revision' sah fuer Renates Zurueckweisung und
Tinos eigene identisch aus - die GUI behalf sich mit einem rein clientseitigen
Set, das bei jedem Reload wieder leer war ("every bullshit is again in my
queue"). Diese Tests sichern die serverseitige, dauerhafte Variante.
"""

from __future__ import annotations

from services.review import ReviewQueue


def _vorlage(queue: ReviewQueue, titel: str = "Testbeitrag") -> str:
    v = queue.vorlegen("content", "dokument", titel, "x" * 320)
    return v["id"]


def test_tinos_revision_setzt_entschieden_von():
    queue = ReviewQueue()
    rid = _vorlage(queue)
    queue.revision(rid, "Zu allgemein", akteur="tino")
    zeile = queue.zeigen(rid)
    assert zeile["status"] == "revision"
    assert zeile["entschieden_von"] == "tino"


def test_renates_revision_setzt_ihren_eigenen_namen():
    queue = ReviewQueue()
    rid = _vorlage(queue)
    queue.revision(rid, "Werbedeutsch drin", akteur="projektleitung")
    zeile = queue.zeigen(rid)
    assert zeile["entschieden_von"] == "projektleitung"


def test_erneutes_vorlegen_setzt_entschieden_von_zurueck():
    """Reicht der Mitarbeiter eine ueberarbeitete Fassung ein, ist das eine
    neue Entscheidungsrunde - die alte Zuordnung darf nicht am neuen,
    ungeprueften Text kleben bleiben."""
    queue = ReviewQueue()
    rid = _vorlage(queue)
    queue.revision(rid, "Zu allgemein", akteur="tino")
    queue.erledigt(rid, inhalt="x" * 320)
    zeile = queue.zeigen(rid)
    assert zeile["status"] == "pruefung"
    assert zeile["entschieden_von"] == ""


def test_liste_gibt_entschieden_von_mit():
    queue = ReviewQueue()
    rid = _vorlage(queue)
    queue.revision(rid, "Zu allgemein", akteur="tino")
    treffer = [v for v in queue.liste(status="alle", limit=200) if v["id"] == rid]
    assert treffer and treffer[0]["entschieden_von"] == "tino"


def test_status_aktiv_laesst_abgeschlossenes_weg():
    """'aktiv' ist fuer die Bestaetigungsliste gedacht: pruefung/offen/revision,
    NICHT abgenommen/abgebrochen. Ohne diese Stufe holte 'alle' bei jedem
    8s-Refresh saemtliche jemals abgenommenen Vorlagen mit (43 von 55 Zeilen
    gemessen 07.09.2026) - reine Ballastfracht ("cleaner? yeah right...")."""
    queue = ReviewQueue()
    offen_id = _vorlage(queue, "Erster Testbeitrag")
    abgenommen_id = _vorlage(queue, "Zweiter Testbeitrag")
    queue.abnehmen(abgenommen_id, akteur="tino")

    aktiv = {v["id"] for v in queue.liste(status="aktiv", limit=200)}
    assert offen_id in aktiv
    assert abgenommen_id not in aktiv


def test_offene_revisionen_gibt_verlauf_mit():
    """Beobachtet 07.09.2026: ein Stueck in Runde 11 zeigte dem Mitarbeiter
    beim naechsten Lauf nur die aktuelle Anmerkung ('zu wenig'), nie die
    Historie der zehn Runden davor - offene_revisionen() (das den Prompt
    speist) selektierte 'verlauf' gar nicht erst.

    Wichtig fuer team_builder.py (build_agent(), 13.09.2026 korrigiert):
    dieser Test zeigt, dass 'verlauf' schon in RUNDE 2 gefuellt ist, nicht
    erst ab Runde 3 - die dortige Bedingung "runde >= 3 and verlauf" blendete
    also genau diese erste, oft entscheidende Wiederholung aus. Die Bedingung
    wurde auf "verlauf vorhanden" allein reduziert; dieser Test sichert die
    Tatsache ab, auf der diese Vereinfachung beruht."""
    queue = ReviewQueue()
    rid = _vorlage(queue)
    queue.revision(rid, "Erster Kritikpunkt", akteur="tino")
    queue.erledigt(rid, inhalt="x" * 320)
    queue.revision(rid, "Zweiter Kritikpunkt", akteur="tino")

    treffer = [r for r in queue.offene_revisionen("content") if r["id"] == rid]
    assert treffer
    assert treffer[0]["runde"] == 2
    assert "Erster Kritikpunkt" in treffer[0]["verlauf"]


def test_zweite_vorlegen_mit_gleichem_titel_erzeugt_keine_duplikat_zeile():
    """offene_gleiche() prueft per SELECT vor dem INSERT - bei ueberlappenden
    Laeufen koennen mehrere Aufrufe die Pruefung gleichzeitig bestehen und
    alle einfuegen (TOCTOU). Live beobachtet 15.09.2026: dieselbe 'Onepager
    KW 36'-Zeile existierte zehnfach, mehrere Zeilen im Millisekunden-Abstand
    angelegt - eindeutig ein Wettlauf. Der partielle Unique-Index (dieselbe
    Absicherung wie Auftragsbuch.erteilen(), 11.09.2026) macht den zweiten
    INSERT unmoeglich; vorlegen() faengt den Konflikt ab und gibt die
    bestehende Zeile zurueck statt eine zweite anzulegen."""
    queue = ReviewQueue()
    erste = queue.vorlegen("content", "dokument", "Onepager KW 36", "x" * 320)
    zweite = queue.vorlegen("content", "dokument", "Onepager KW 36", "y" * 320)

    assert zweite["id"] == erste["id"]
    treffer = [z for z in queue.liste(status="alle", limit=200) if z["titel"] == "Onepager KW 36"]
    assert len(treffer) == 1


def test_mehrere_grafik_zeilen_mit_gleichem_titel_bleiben_erlaubt():
    """Ausnahme vom Unique-Index: designer legt pro Karussell-Folie eine
    EIGENE 'grafik'-Zeile mit demselben Titel wie der Post an - team_gate.py
    zaehlt genau diese Zeilen fuer die Bild-Anzahl-Pflicht (§3, 13.09.2026).
    Mehrere Zeilen mit gleichem (agent, art='grafik', titel) sind hier
    gewolltes Verhalten und duerfen der Race-Absicherung nicht zum Opfer
    fallen."""
    queue = ReviewQueue()
    erste = queue.vorlegen("designer", "grafik", "Karussell: 5 Wege", quelle="austausch/bilder/folie1.png")
    zweite = queue.vorlegen("designer", "grafik", "Karussell: 5 Wege", quelle="austausch/bilder/folie2.png")

    assert zweite["id"] != erste["id"]
    treffer = [z for z in queue.liste(status="alle", limit=200, art="grafik") if z["titel"] == "Karussell: 5 Wege"]
    assert len(treffer) == 2


def test_revision_bei_stau_schwelle_meldet_sich_bei_tino():
    """Live beobachtet 15.09.2026: ein Onepager erreichte Runde 84, weil
    keine Meldung ausserhalb der normalen Revisions-Benachrichtigung darauf
    hinwies, dass etwas strukturell festgefahren ist - die Modell-Eskalation
    (ab Runde 3) half nicht, weil die Ursache kein Qualitaetsproblem war.
    Ab STAU_SCHWELLE (bzw. jedem Vielfachen davon) muss revision() eine
    eigene, klar erkennbare Meldung absetzen."""
    from services.notifications import NotificationService
    from services.database import connection
    queue = ReviewQueue()
    rid = _vorlage(queue)
    with connection() as db:
        db.execute("UPDATE reviews SET runde=? WHERE id=?", (ReviewQueue.STAU_SCHWELLE, rid))

    queue.revision(rid, "Immer noch derselbe Fehler")

    meldungen = NotificationService.list()
    assert any("festgefahren" in n.get("title", "").lower() for n in meldungen)
    assert any(f"Runde {ReviewQueue.STAU_SCHWELLE}" in n.get("title", "") for n in meldungen)


def test_revision_unterhalb_der_stau_schwelle_meldet_sich_nicht():
    from services.notifications import NotificationService
    from services.database import connection
    queue = ReviewQueue()
    rid = _vorlage(queue)
    with connection() as db:
        db.execute("UPDATE reviews SET runde=? WHERE id=?", (3, rid))

    vor = len(NotificationService.list())
    queue.revision(rid, "Noch ein normaler Einwand")
    nach = NotificationService.list()

    assert not any("festgefahren" in n.get("title", "").lower() for n in nach)


def test_abnehmen_verschiebt_vom_team_datei_nach_freigegeben(tmp_path, monkeypatch):
    """austausch/vom-team/ ist ausdruecklich die Warteflaeche VOR der
    Freigabe (tools/austausch.py) - live beobachtet: der Ordner
    austausch/freigegeben/ blieb seit seiner Anlage komplett leer, niemand
    rief die vorhandene freigeben()-Funktion je auf. Tinos Abnahme HIER ist
    der reale Freigabe-Moment und muss die Datei jetzt automatisch
    mitverschieben (Tino, 15.09.2026: "content is putting documents ito
    folder they dont allowed to unill approval")."""
    import tools.austausch as austausch_modul
    monkeypatch.setattr(austausch_modul, "AUSTAUSCH_DIR", tmp_path)
    vom_team = tmp_path / "vom-team"
    vom_team.mkdir()
    (vom_team / "onepager_final.html").write_text("<html></html>", encoding="utf-8")

    queue = ReviewQueue()
    rid = queue.vorlegen("content", "dokument", "Testbeitrag", "x" * 320,
                         quelle="austausch/vom-team/onepager_final.html")["id"]
    queue.abnehmen(rid, akteur="tino")

    assert not (vom_team / "onepager_final.html").exists()
    assert (tmp_path / "freigegeben" / "onepager_final.html").exists()


def test_offene_gleiche_erkennt_unterschiedliche_bindestrich_zeichen():
    """Live beobachtet 14.09.2026: dieselbe 'GPT-6 Astra'-Postidee existierte
    als drei getrennte Zeilen ueber drei Tage, weil der Bindestrich mal ein
    gewoehnlicher Bindestrich (U+002D), mal ein Non-Breaking-Hyphen (U+2011)
    war - jede 'neue' Zeile begann bei runde=1 ohne die Historie der
    vorherigen Versuche."""
    queue = ReviewQueue()
    queue.vorlegen("social", "post", "Nurovelle präsentiert GPT-6 Astra", "x" * 320)

    treffer = queue.offene_gleiche("social", "post", "Nurovelle präsentiert GPT‑6 Astra")

    assert treffer is not None


def test_offene_gleiche_ignoriert_angehaengte_rundenzahl():
    """Ein Mitarbeiter, der manuell '(Runde 23)' an den Titel anhaengt, um
    die Rundenzahl selbst mitzuzaehlen (statt sich auf die echte runde-Spalte
    zu verlassen), darf damit nicht versehentlich eine neue, unabhaengige
    Zeile erzeugen."""
    queue = ReviewQueue()
    queue.vorlegen("social", "post", "Nurovelle präsentiert GPT-6 Astra", "x" * 320)

    treffer = queue.offene_gleiche("social", "post", "Nurovelle präsentiert GPT-6 Astra (Runde 23)")

    assert treffer is not None


def test_offene_gleiche_bleibt_bei_wirklich_anderem_titel_leer():
    queue = ReviewQueue()
    queue.vorlegen("social", "post", "Nurovelle präsentiert GPT-6 Astra", "x" * 320)

    treffer = queue.offene_gleiche("social", "post", "Ein komplett anderer Beitrag")

    assert treffer is None
