"""Chef- und Betriebswerkzeuge für Jude selbst.

Abnahme und Team-Läufe gab es bisher nur als GUI-Endpunkte –
im Gespräch konnte Jude die Fragen "gibt es was abzunehmen?", "wer hat die
Tokens verbraucht?" oder "was hat das Team heute produziert?" gar nicht
beantworten und schwafelte stattdessen. Diese Werkzeuge schließen die Lücke.
"""

from __future__ import annotations

from core.tool_registry import Tool, ToolRegistry


def _schema(properties: dict, required: list[str] | None = None) -> dict:
    result = {"type": "object", "properties": properties}
    if required:
        result["required"] = required
    return result


def abnahme_liste() -> dict:
    """Offene Abnahmen (bei Tino) und hängende Chefprüfungen (bei Jude)."""
    from services.review import ReviewQueue
    queue = ReviewQueue()
    kurz = lambda v: {"id": v["id"], "agent": v.get("person") or v["agent"],
                      "art": v["art"], "titel": v["titel"], "seit": v["created_at"][:16]}
    return {"zur_abnahme_bei_tino": [kurz(v) for v in queue.liste(status="offen")],
            "wartet_auf_chefpruefung": [kurz(v) for v in queue.zur_pruefung()]}


def abnahme_zeigen(review_id: str) -> dict:
    from services.review import ReviewQueue
    return ReviewQueue().zeigen(review_id)


def abnahme_abnehmen(review_id: str, anmerkung: str = "") -> dict:
    from services.review import ReviewQueue
    return ReviewQueue().abnehmen(review_id, anmerkung)


def abnahme_revision(review_id: str, anmerkung: str) -> dict:
    from services.review import ReviewQueue
    return ReviewQueue().revision(review_id, anmerkung)


def team_laeufe(limit: int = 10) -> list[dict]:
    """Die letzten Läufe der Mitarbeiter: wer, wann, womit, wie teuer."""
    from services.database import connection
    limit = max(1, min(int(limit), 50))
    with connection() as db:
        zeilen = db.execute(
            "SELECT created_at, agent, model, status, task, "
            "COALESCE(input_tokens,0)+COALESCE(output_tokens,0) AS tokens "
            "FROM agent_runs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [{"wann": z[0][:16], "agent": z[1], "modell": z[2], "status": z[3],
             "aufgabe": (z[4] or "")[:80], "tokens": z[5]} for z in zeilen]


def register(registry: ToolRegistry) -> None:
    registry.register(Tool("abnahme_liste",
                           "Auflisten, was zur Abnahme ansteht: offen bei Tino und hängend in Judes Chefprüfung.",
                           abnahme_liste, _schema({})))
    registry.register(Tool("abnahme_zeigen",
                           "Eine Abnahme-Vorlage vollständig anzeigen (Inhalt, Verfasser, Historie).",
                           abnahme_zeigen, _schema({"review_id": {"type": "string"}}, ["review_id"])))
    registry.register(Tool("abnahme_abnehmen",
                           "Eine offene Vorlage abnehmen – nur wenn Tino es ausdrücklich sagt.",
                           abnahme_abnehmen,
                           _schema({"review_id": {"type": "string"}, "anmerkung": {"type": "string"}},
                                   ["review_id"])))
    registry.register(Tool("abnahme_revision",
                           "Eine Vorlage mit Anmerkung zur Überarbeitung an den Verfasser zurückgeben.",
                           abnahme_revision,
                           _schema({"review_id": {"type": "string"}, "anmerkung": {"type": "string"}},
                                   ["review_id", "anmerkung"])))
    registry.register(Tool("team_laeufe",
                           "Letzte Läufe der Mitarbeiter anzeigen: wer lief wann, mit welchem Modell, Status, Tokens.",
                           team_laeufe, _schema({"limit": {"type": "integer"}})))


def register_context(registry: ToolRegistry, router=None, **_kontext) -> None:
    if router is None:
        return

    def chefpruefung_nachholen() -> dict:
        """Hängende Chefprüfungen jetzt durchführen statt auf den nächsten
        Lauf des Verfassers zu warten – sonst bleibt eine Vorlage tagelang
        liegen (Beispiel: Launch-Post vom 13.08.)."""
        from services.review import ReviewQueue
        from services.team import SubAgentService
        agenten = sorted({v["agent"] for v in ReviewQueue().zur_pruefung()})
        dienst = SubAgentService(registry, router)
        ergebnisse = []
        for name in agenten:
            try:
                ergebnisse.extend(dienst._chefpruefung(name))
            except Exception as exc:
                ergebnisse.append({"agent": name, "fehler": str(exc)})
        return {"geprueft": len(ergebnisse), "ergebnisse": ergebnisse}

    def dokument_zustellen(datei: str, empfaenger: list, hinweis: str = "") -> dict:
        """Ein von Tino übergebenes Dokument den betreffenden Mitarbeitern
        zustellen: die Notiz steht in deren nächstem Systemprompt."""
        from tools.austausch import AUSTAUSCH_DIR, _dateiname
        from services.team import SubAgentService
        name = _dateiname(datei)
        pfad = AUSTAUSCH_DIR / "an-team" / name
        if not pfad.is_file():
            vorhanden = ", ".join(p.name for p in sorted((AUSTAUSCH_DIR / "an-team").glob("*"))
                                  if p.is_file()) or "keine"
            raise ValueError(f"Keine Datei {name!r} in an-team/. Vorhanden: {vorhanden}.")
        dienst = SubAgentService(registry, router)
        bekannt = {a["name"].casefold(): a["name"] for a in dienst.list()}
        zugestellt, unbekannt = [], []
        for kollege in (empfaenger if isinstance(empfaenger, list) else [empfaenger]):
            schluessel = str(kollege).strip().casefold()
            if schluessel not in bekannt:
                unbekannt.append(str(kollege))
                continue
            dienst.remember(bekannt[schluessel],
                            f"[Dokument von Tino] austausch/an-team/{name}"
                            + (f" – {hinweis}" if hinweis else "")
                            + f". Lies es mit read_project_file('austausch/an-team/{name}').")
            zugestellt.append(bekannt[schluessel])
        return {"datei": name, "zugestellt": zugestellt, "unbekannt": unbekannt}

    # Wie oft der Wächter denselben Rückstand pro Mitarbeiter re-erkannte und
    # jedes Mal einen NEUEN Auftrag anlegte, statt den vorhandenen offenen zu
    # nutzen (beobachtet 07.09.: 45 gleichzeitig offene Aufträge, allein 23
    # für "social" - u.a. acht separate "Wochen-Beitrag fehlt"-Aufträge für
    # dieselbe Lücke). Harte Sperre statt Prosa-Hinweis, nach demselben
    # Muster wie notion_db.create()'s Dopplungssperre.
    MAX_UNERLEDIGT_JE_MITARBEITER = 3

    def auftrag_erteilen(agent: str, titel: str, beschreibung: str = "",
                         faellig_am: str = "", sofort_starten: bool = True) -> dict:
        """Auftrag ins Auftragsbuch UND (standardmäßig) sofort losarbeiten lassen."""
        from services.auftraege import Auftragsbuch
        from services.team import SubAgentService
        dienst = SubAgentService(registry, router)
        bekannt = {a["name"].casefold() for a in dienst.list()}
        if str(agent).strip().casefold() not in bekannt:
            raise ValueError(f"Kein Mitarbeiter namens {agent!r}. Bekannt: {', '.join(sorted(bekannt))}.")
        from services.team import SubAgentService as _SAS
        if str(agent).strip().casefold() == _SAS.REDAKTEUR:
            raise ValueError(
                f"{_SAS.REDAKTEUR} legt nie selbst etwas vor (siehe seine Rolle/"
                "AUSNAHME VON DER ABNAHME-PFLICHT und die fehlende submit_for_review-"
                "Berechtigung in team_builder.py) - ein direkt an ihn erteilter Auftrag "
                "kann NIE auf 'vorgelegt' wechseln, egal wie oft er ausgefuehrt wird "
                "(beobachtet 07.09.2026: Auftrag blieb trotz fertigem Text 'in_arbeit'). "
                "Erteile den Auftrag stattdessen dem Mitarbeiter, der den Text tatsaechlich "
                "braucht und vorlegt (z.B. content oder social) - der beauftragt "
                f"{_SAS.REDAKTEUR} intern per write_copy.")
        buch = Auftragsbuch()
        unerledigt = buch.unerledigt_fuer(agent)
        if len(unerledigt) >= MAX_UNERLEDIGT_JE_MITARBEITER:
            vorhandene = "; ".join(f"[{u['id']}] {u['titel']} ({u['status']})" for u in unerledigt)
            raise ValueError(
                f"{agent} hat bereits {len(unerledigt)} unerledigte Aufträge, mehr werden "
                f"nicht angelegt: {vorhandene}. Prüfe erst per auftraege_liste(agent=..., "
                "status='alle'), ob einer davon die gleiche Lücke abdeckt - dann brauchst "
                "du keinen neuen. Ist wirklich alles unabhaengige, laufende Arbeit, zuerst "
                "einen mit auftrag_abbrechen schliessen oder abwarten, bis einer abgenommen ist.")
        a = buch.erteilen(agent, titel, beschreibung, str(faellig_am).strip() or None)
        from services.team_availability import paused_spec
        if sofort_starten and paused_spec(dienst, agent):
            return {"auftrag": a, "hinweis": "Mitarbeiter pausiert; Auftrag bleibt offen, kein Start."}
        if sofort_starten:
            buch.status_setzen(a["id"], "in_arbeit")
            lauf = dienst.run(agent, f"AUFTRAG [{a['id']}]: {titel}\n{beschreibung}\n"
                              f"Lege das Ergebnis mit submit_for_review vor und gib "
                              f"auftrag_id='{a['id']}' an.")
            return {"auftrag": a, "lauf_status": lauf.get("status"),
                    "antwort": (lauf.get("answer") or "")[:400]}
        return {"auftrag": a, "hinweis": "Notiert. Der Wächter oder ein späterer Start fasst nach."}

    def auftraege_liste(status: str = "offen") -> list[dict]:
        from services.auftraege import Auftragsbuch
        return Auftragsbuch().liste(status=status, limit=100)

    def auftrag_abbrechen(auftrag_id: str) -> dict:
        from services.auftraege import Auftragsbuch
        return Auftragsbuch().abbrechen(auftrag_id)

    def revisionen_nacharbeiten() -> dict:
        """Jeder Mitarbeiter mit einer offenen Revision (Vorlage oder zurückgewiesene
        Aktion), der gerade nichts tut, bekommt sie direkt zur Bearbeitung – statt
        tagelang liegenzubleiben, bis zufällig ein anderer Auftrag ihn ohnehin
        laufen lässt. Anders als team_tagesrunde läuft hier NICHT jeder Mitarbeiter
        mit, nur wer wirklich etwas offen hat und gerade frei ist.

        Läuft parallel statt nacheinander: jeder Kandidat startet in einem
        eigenen Thread, statt einen einzigen Scheduler-Worker-Slot für die
        gesamte Kette zu blockieren – sonst wartet z. B. content auf sechs
        fremde Revisionen vor ihm in der Schlange, obwohl zwei weitere
        Worker-Slots die ganze Zeit frei wären."""
        import threading
        from services.review import ReviewQueue
        from services.team import SubAgentService
        from services.database import connection
        with connection() as db:
            laufend = {r["agent"] for r in db.execute(
                "SELECT DISTINCT agent FROM agent_runs WHERE status='laufend'")}
        from services.team_availability import paused_spec
        dienst = SubAgentService(registry, router)
        queue = ReviewQueue()
        designer_pausiert = bool(paused_spec(dienst, "designer"))
        offen: dict[str, int] = {}
        for row in queue.agenten_mit_offenen_revisionen():
            anzahl = row["anzahl"]
            if designer_pausiert:
                anzahl = sum(not queue.wartet_auf_layout(v)
                             for v in queue.offene_revisionen(row["agent"]))
            if anzahl:
                offen[row["agent"]] = offen.get(row["agent"], 0) + anzahl
        with connection() as db:
            for row in db.execute(
                    "SELECT agent, COUNT(*) AS anzahl FROM confirmations "
                    "WHERE status='revision' AND agent!='' GROUP BY agent"):
                offen[row["agent"]] = offen.get(row["agent"], 0) + row["anzahl"]
        bekannt = {a["name"] for a in dienst.list() if not a.get("pausiert")}
        # Obergrenze gleichzeitiger Laeufe aus diesem Tick: drei parallele
        # cloud_openai_terra-Aufrufe haben am 05.09.2026 das gesamte OpenAI-
        # Guthaben in ~3 Minuten verbraucht (Sperre bis Mitternacht). Wer hier
        # nicht drankommt, wartet einfach bis zum naechsten Tick (5 Min.) -
        # kein Datenverlust, nur gestaffelt statt aller auf einmal.
        # Auf 1 gesenkt (12./13.09.2026, Tino: "sure reduce it"): OpenAI,
        # Anthropic und BEIDE Ollama-Cloud-Konten waren gleichzeitig ohne
        # Guthaben/Kontingent - jede Kette landete beim lokalen qwen3:8b, das
        # nur eine Anfrage gleichzeitig bedient (-np 1). Zwei bis drei
        # gleichzeitige Laeufe stauten sich davor: ein triviales "sag hi"
        # brauchte gemessen 42 echte Sekunden statt der ueblichen Zeit, und
        # keiner der gestauten Laeufe kam innerhalb des 45s-Timeouts durch -
        # alle scheiterten, keiner. Sobald wieder ein bezahlter/Cloud-Anbieter
        # freigeschaltet ist, darf das wieder hoeher stehen - waehrend ALLES
        # auf dem einen lokalen Modell laeuft, ist 1 die einzige Zahl, bei
        # der ueberhaupt jemand fertig wird statt dass alle sich gegenseitig
        # blockieren.
        MAX_GLEICHZEITIG = 1

        def _starte(agent_name: str) -> None:
            try:
                dienst.run(agent_name,
                          "Du hast offene Revisionen – Vorlagen oder zurückgewiesene Aktionen, "
                          "die auf deine Überarbeitung warten (siehe oben im Systemprompt). "
                          "Arbeite sie ab, bevor du etwas Neues beginnst.")
            except Exception as exc:
                try:
                    from services.notifications import NotificationService
                    NotificationService().create(
                        "scheduled_error", f"Revisionsnacharbeit {agent_name} fehlgeschlagen", str(exc)[:300])
                except Exception:
                    pass

        # Reihenfolge mischen statt der festen Dict-/SQL-Reihenfolge zu
        # folgen: sonst gewinnen bei mehr offenen Kandidaten als
        # MAX_GLEICHZEITIG immer dieselben zwei (wer zufaellig zuerst aus der
        # Abfrage kommt) die beiden Slots - jeden Tick, unbegrenzt. Gemessen
        # 11.09.2026: engineer und designer standen bei jedem einzelnen Tick
        # seit ueber einer Stunde auf 'gestartet', scraper/social/sequencer/
        # content jedes Mal auf 'wartet_auf_naechsten_tick' - kein einziges
        # Mal drangekommen, obwohl der Tick alle 5 Minuten lief.
        import random
        eintraege = list(offen.items())
        random.shuffle(eintraege)
        gestartet, uebersprungen, wartet = [], [], []
        for agent_name, anzahl in eintraege:
            if agent_name not in bekannt:
                continue
            if agent_name in laufend:
                uebersprungen.append(agent_name)
                continue
            if len(gestartet) >= MAX_GLEICHZEITIG:
                wartet.append(agent_name)
                continue
            threading.Thread(target=_starte, args=(agent_name,), daemon=True).start()
            gestartet.append({"agent": agent_name, "anzahl": anzahl})
        return {"gestartet": gestartet, "schon_aktiv_uebersprungen": uebersprungen,
                "wartet_auf_naechsten_tick": wartet}

    def auftraege_nacharbeiten() -> dict:
        """Jeder Mitarbeiter mit einem echten offenen Auftrag (offen/in_arbeit),
        der gerade nichts tut, bekommt ihn direkt zur Bearbeitung – sonst
        bleibt ein Auftrag liegen, bis jemand ihn von Hand anstoesst (beobachtet
        07.09.2026: alle alten Tagesjobs liefen mit erfundenem Pauschaltext und
        wurden deaktiviert; seitdem arbeitete niemand mehr automatisch am
        Auftragsbuch - "still whole bunch of jobs nobody is working omn").
        Dispatcht mit demselben konkreten Auftragstext wie auftrag_erteilen
        selbst - kein erfundener Pauschalsatz. redakteur bleibt aussen vor
        (legt nie selbst vor, siehe auftrag_erteilen's eigene Sperre)."""
        import threading
        from services.auftraege import Auftragsbuch
        from services.team import SubAgentService
        from services.database import connection
        with connection() as db:
            laufend = {r["agent"] for r in db.execute(
                "SELECT DISTINCT agent FROM agent_runs WHERE status='laufend'")}
        buch = Auftragsbuch()
        dienst = SubAgentService(registry, router)
        agenten = dienst.list()
        bekannt = {a["name"]: a for a in agenten}
        from services.team_availability import paused_spec
        from services.review import ReviewQueue
        layout_queue = ReviewQueue() if paused_spec(dienst, "designer") else None

        def bearbeitbar(auftrag: dict) -> bool:
            if layout_queue is None or not auftrag.get("review_id"):
                return True
            try:
                return not layout_queue.wartet_auf_layout(layout_queue.zeigen(auftrag["review_id"]))
            except KeyError:
                return True

        # Gleiche Obergrenze und Begruendung wie revisionen_nacharbeiten oben.
        MAX_GLEICHZEITIG = 1

        def _starte(agent_name: str, auftraege: list[dict]) -> None:
            try:
                if len(auftraege) == 1:
                    auftrag = auftraege[0]
                    aufgabe = (f"AUFTRAG [{auftrag['id']}]: {auftrag['titel']}\n{auftrag['beschreibung']}\n"
                              f"Lege das Ergebnis mit submit_for_review vor und gib "
                              f"auftrag_id='{auftrag['id']}' an.")
                else:
                    # Bisher bekam der Mitarbeiter IMMER nur seinen aeltesten
                    # offenen Auftrag - haengt der an jemand anderem fest (z.B.
                    # designer wartet seit Tagen auf Heinz' Skript fuer den
                    # aeltesten Reel-Auftrag), meldete sie jeden Tick erneut
                    # denselben Blocker, waehrend zwei andere, tatsaechlich
                    # bearbeitbare Auftraege (fehlende Bildmotive) nie an die
                    # Reihe kamen (gemessen 12.09.2026: derselbe Auftrag lief
                    # ueber 20 Stunden lang bei jedem Tick erneut, ohne
                    # Fortschritt). Jetzt die ganze Liste, mit der Bitte, den
                    # zu waehlen, an dem wirklich Fortschritt moeglich ist.
                    liste = "\n".join(
                        f"- [{a['id']}] {a['titel']}: {a['beschreibung']}" for a in auftraege)
                    aufgabe = (
                        "Du hast mehrere offene Auftraege. Bearbeite den, an dem du JETZT "
                        "wirklich weiterkommst - ist der aelteste durch jemand anderen blockiert "
                        "(z.B. fehlendes Skript/Material von einem Kollegen), nimm einen der "
                        "anderen, statt nur denselben Blocker erneut zu melden:\n" + liste +
                        "\nLege das Ergebnis mit submit_for_review vor und gib die passende "
                        "auftrag_id an.")
                dienst.run(agent_name, aufgabe)
            except Exception as exc:
                try:
                    from services.notifications import NotificationService
                    NotificationService().create(
                        "scheduled_error", f"Auftragsnacharbeit {agent_name} fehlgeschlagen", str(exc)[:300])
                except Exception:
                    pass

        # Reihenfolge mischen statt der festen Dict-Reihenfolge zu folgen -
        # sonst gewinnen bei mehr offenen Kandidaten als MAX_GLEICHZEITIG
        # jedes Mal dieselben zuerst gelisteten Mitarbeiter die beiden Slots,
        # unbegrenzt (genau der Fehler, der am 11.09.2026 fuer
        # revisionen_nacharbeiten gefunden und behoben wurde - hier nie
        # nachgezogen. Gemessen 12.09.2026: content/designer liefen bei jedem
        # Tick, social/sequencer standen trotz drei offener Auftraege jedes
        # Mal nur auf 'wartet_auf_naechsten_tick').
        import random
        eintraege = list(bekannt.items())
        random.shuffle(eintraege)

        gestartet, uebersprungen, wartet = [], [], []
        for agent_name, spec in eintraege:
            if agent_name == SubAgentService.REDAKTEUR or spec.get("pausiert"):
                continue
            offen = [a for a in buch.offene_fuer(agent_name) if bearbeitbar(a)]
            if not offen:
                continue
            if agent_name in laufend:
                uebersprungen.append(agent_name)
                continue
            if len(gestartet) >= MAX_GLEICHZEITIG:
                wartet.append(agent_name)
                continue
            threading.Thread(target=_starte, args=(agent_name, offen), daemon=True).start()
            gestartet.append({"agent": agent_name, "auftraege": [a["id"] for a in offen],
                              "titel": offen[0]["titel"] if len(offen) == 1 else f"{len(offen)} offene Auftraege"})
        return {"gestartet": gestartet, "schon_aktiv_uebersprungen": uebersprungen,
                "wartet_auf_naechsten_tick": wartet}

    def rolle_aktualisieren(agent: str, neuer_text: str) -> dict:
        """Rollen-Prompt eines Mitarbeiters ersetzen – nur nach Tinos Bestätigung."""
        from services.team import SubAgentService
        dienst = SubAgentService(registry, router)
        spec = dienst.get(agent)
        if spec is None:
            raise KeyError(f"Kein Mitarbeiter namens {agent!r}.")
        neuer_text = str(neuer_text).strip()
        if len(neuer_text) < 20:
            raise ValueError("Der neue Rollen-Text ist zu kurz.")
        daten = dienst._load()
        daten[dienst._key(agent)]["role"] = neuer_text
        dienst._save(daten)
        return {"agent": spec["name"], "rolle_aktualisiert": True}

    registry.register(Tool("dokument_zustellen",
                           "Ein Dokument aus austausch/an-team den betreffenden Mitarbeitern zustellen "
                           "(landet als Notiz in deren nächstem Lauf).",
                           dokument_zustellen,
                           _schema({"datei": {"type": "string"},
                                    "empfaenger": {"type": "array", "items": {"type": "string"}},
                                    "hinweis": {"type": "string"}}, ["datei", "empfaenger"])))

    registry.register(Tool("auftrag_erteilen",
                           "Einem Mitarbeiter einen verfolgbaren Auftrag erteilen (Auftragsbuch) und "
                           "ihn standardmäßig sofort daran arbeiten lassen.",
                           auftrag_erteilen,
                           _schema({"agent": {"type": "string"}, "titel": {"type": "string"},
                                    "beschreibung": {"type": "string"},
                                    "faellig_am": {"type": "string", "description": "ISO-Datum/Zeit, optional"},
                                    "sofort_starten": {"type": "boolean"}},
                                   ["agent", "titel"])))
    registry.register(Tool("auftraege_liste",
                           "Aufträge im Auftragsbuch auflisten (Status: offen, in_arbeit, vorgelegt, "
                           "abgenommen, abgebrochen oder alle).",
                           auftraege_liste, _schema({"status": {"type": "string"}})))
    registry.register(Tool("auftrag_abbrechen",
                           "Einen Auftrag abbrechen – nur wenn Tino es sagt.",
                           auftrag_abbrechen,
                           _schema({"auftrag_id": {"type": "string"}}, ["auftrag_id"])))
    registry.register(Tool("rolle_aktualisieren",
                           "Rollen-Prompt eines Mitarbeiters ersetzen (nach Prompt-Diagnose) – "
                           "erfordert Tinos ausdrückliche Bestätigung.",
                           rolle_aktualisieren,
                           _schema({"agent": {"type": "string"}, "neuer_text": {"type": "string"}},
                                   ["agent", "neuer_text"]),
                           confirm_action="update_agent"))

    registry.register(Tool("chefpruefung_nachholen",
                           "Hängende Chefprüfungen sofort durchführen, damit fertige Vorlagen bei Tino ankommen.",
                           chefpruefung_nachholen, _schema({})))
    registry.register(Tool("revisionen_nacharbeiten",
                           "Jeden Mitarbeiter mit offener Revision (Vorlage oder zurückgewiesene Aktion), "
                           "der gerade nichts tut, direkt daran arbeiten lassen – nur diese, nicht das "
                           "ganze Team (nutzt der Scheduler periodisch; manuell aufrufbar).",
                           revisionen_nacharbeiten, _schema({})))
    registry.register(Tool("auftraege_nacharbeiten",
                           "Jeden Mitarbeiter mit einem echten offenen Auftrag im Auftragsbuch (offen/"
                           "in_arbeit), der gerade nichts tut, direkt daran arbeiten lassen – mit dem "
                           "echten Auftragstext, kein erfundener Pauschalsatz (nutzt der Scheduler "
                           "periodisch; manuell aufrufbar).",
                           auftraege_nacharbeiten, _schema({})))
