"""Deterministische Qualitaets-Gates, die ein Erzeugnis besteht, bevor es
ueberhaupt zu einer Ermessensfrage wird - aus ``services.team.SubAgentService``
ausgelagert (Teil 3, Stage C des Refactorings). Reine Verschiebung: jede
Pruefung, jede Reihenfolge, jeder Text ist unveraendert.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: Wie lang ein gemeinsamer Titel-Abschnitt mindestens sein muss, um zwei
#: Vorlagen als "dieselbe Sache" zu werten (siehe _titel_passt() unten).
_TITEL_MINDESTUEBEREINSTIMMUNG = 25


def _titel_passt(a: str, b: str) -> bool:
    """Meint 'a' dieselbe Sache wie 'b'? Bis 15.09.2026 verlangte das
    Bild/Layout-Gate exakte Titel-Gleichheit zwischen Post/Onepager und der
    zugehoerigen 'grafik'-Vorlage - live beobachtet: designer (Heike) reichte
    ein echtes, fertiges Bild ein ("Nurovelle: Effizienz im Kundenservice
    durch KI-gestützte Chatbots"), waehrend der Onepager selbst
    "Effizienz im Kundenservice durch KI-gestützte Chatbots – Onepager KW 36"
    hiess - derselbe Kerntitel, aber mit eigenem Praefix/Suffix. Das Gate sah
    beide als unabhaengig an und liess den Onepager 84 Runden lang auf ein
    Bild warten, das laengst vorlag. Statt exakter Gleichheit zaehlt jetzt der
    laengste gemeinsame zusammenhaengende Abschnitt (ueber
    _titel_normalisiert() aus review.py fuer Bindestrich-/Rundenzahl-
    Varianten) - 25 Zeichen sind bewusst grosszuegig, ein zufaelliges
    25-Zeichen-Match zwischen zwei WIRKLICH verschiedenen Titeln ist
    praktisch ausgeschlossen, waehrend echte Kerntitel (wie oben, 54 Zeichen
    gemeinsam) zuverlaessig erkannt werden."""
    from services.review import _titel_normalisiert
    a_norm, b_norm = _titel_normalisiert(a), _titel_normalisiert(b)
    if not a_norm or not b_norm:
        return False
    if a_norm == b_norm:
        return True
    treffer = difflib.SequenceMatcher(None, a_norm, b_norm).find_longest_match(
        0, len(a_norm), 0, len(b_norm))
    return treffer.size >= _TITEL_MINDESTUEBEREINSTIMMUNG


class ContentGate:
    #: Prueft seit 04.09.2026 aktiv, was die deterministischen Gates
    #: bestanden hat - loest die automatische Judes-Pruefung ab.
    PROJEKTLEITUNG = "projektleitung"

    #: Was ein Erzeugnis je Art mindestens an Text haben muss, damit es eine
    #: Abnahme wert ist. Gemessen 04.09.2026: 86 der 295 Vorlagen lagen unter
    #: 100 Zeichen, die kuerzeste E-Mail enthielt als Inhalt exakt ihren
    #: eigenen Titel ("Kostenlose KI-Potenzialanalyse", 30 Zeichen). Es gab
    #: dafuer bis dahin keine untere Schranke – ``inhalt`` hatte schlicht "" als
    #: Vorgabewert. Bei 'grafik' ist der Text nur das Konzept, das Erzeugnis ist
    #: die Bilddatei; deshalb dort die niedrigste Schranke.
    MINDESTLAENGE = {"email": 300, "newsletter": 500, "sequenz": 300,
                     "dokument": 300, "recherche": 250, "post": 150,
                     "grafik": 80, "sonstiges": 80}

    #: Ordner, unter denen ein projektrelativer Pfad wirklich liegen kann. Nur
    #: fuer diese wird die Existenz erzwungen – so bleibt eine Quellenangabe wie
    #: 'nurovelle.de/analyse.html' oder eine http-Adresse unangetastet.
    PROJEKT_ORDNER = ("austausch/", "data/", "project_files/", "images/",
                      "AGENT/", "backups/", "models/")

    @classmethod
    def _fehlende_datei(cls, pfad: str) -> str | None:
        """Gibt den Pfad zurueck, wenn er eine Datei meint, die es nicht gibt."""
        from core.paths import JUDE_DIR
        pfad = str(pfad).strip().strip('"').strip("'")
        if not pfad or "://" in pfad or pfad.lower().startswith("www."):
            return None
        kandidat = Path(pfad)
        if kandidat.is_absolute():
            return None if kandidat.is_file() else pfad
        if not pfad.startswith(cls.PROJEKT_ORDNER):
            return None
        return None if (JUDE_DIR / pfad).is_file() else pfad

    @classmethod
    def _bilddateien(cls, quelle: str) -> list[str]:
        """Die in ``quelle`` genannten Bilder, die es wirklich gibt."""
        from core.paths import JUDE_DIR
        treffer = []
        for pfad in str(quelle).split(","):
            pfad = pfad.strip().strip('"').strip("'")
            # .svg dazu (04.09.2026) - grafik_infografik/grafik_onepager legen
            # echte SVG-Dateien mit verlaesslich lesbarem Text ab (Wortmarke,
            # Kennzahlen), kein von einem Bildgenerator gerendertes Pixelbild.
            if not re.search(r"\.(png|jpe?g|webp|gif|svg)(\?|$)", pfad, re.I):
                continue
            voll = Path(pfad) if Path(pfad).is_absolute() else JUDE_DIR / pfad
            if voll.is_file():
                treffer.append(pfad)
        return treffer

    #: Live beobachtet 15.09.2026: ein "Onepager"-'inhalt' bestand komplett aus
    #: "Der Onepager 'X' wurde finalisiert und ist nun vollstaendig fertig. Der
    #: Inhalt umfasst eine detaillierte Analyse..." - eine STATUSMELDUNG UEBER
    #: das Stueck, nicht das Stueck selbst. Der eigentliche Text lag in einer
    #: Datei ausserhalb des Projekts (quelle: 'Nurovelle-Homepage-Repo/...'),
    #: die die Abnahme-Vorschau nicht oeffnen kann - Tino stand vor einer
    #: leeren Karte ohne jede Moeglichkeit zu sehen, was er da freigeben soll.
    #: MINDESTLAENGE allein fing das nicht ab: eine ausfuehrliche Ankuendigung
    #: ist laenger als das Minimum, ohne ein einziges Wort echten Inhalts zu
    #: enthalten. Erkennungsmerkmal: der Text SPRICHT UEBER das Stueck in der
    #: dritten Person statt IHM zu sein - ein echter Onepager/eine echte
    #: E-Mail faengt nie mit "Der/Die/Das X wurde finalisiert/fertig..." an.
    META_ANKUENDIGUNG = re.compile(
        r"^(der|die|das)\s+\S.{0,160}?\s+(wurde|ist)\s+"
        r"(finalisiert|abgeschlossen|fertig(gestellt)?|bereit)\b",
        re.IGNORECASE)

    @classmethod
    def _laenge_pruefen(cls, art: str, inhalt: str, neu: bool) -> None:
        """Zu kurz ist kein Erzeugnis. Bei einer Ueberarbeitung ohne neuen Text
        bleibt der alte stehen (COALESCE in ``ReviewQueue.erledigt``) – dann
        gibt es hier nichts zu pruefen."""
        text = str(inhalt or "").strip()
        if not neu and not text:
            return
        mindest = cls.MINDESTLAENGE.get(str(art).strip().lower(), 80)
        if len(text) < mindest:
            raise ValueError(
                f"Zu kurz zum Vorlegen: {len(text)} Zeichen, '{art}' braucht mindestens "
                f"{mindest}. Der Inhalt gehoert vollstaendig in 'inhalt' – nicht nur der "
                f"Titel, keine Ankuendigung, kein Verweis auf eine Datei. Erst schreiben, "
                f"dann vorlegen.")
        if cls.META_ANKUENDIGUNG.match(text):
            raise ValueError(
                "Das ist eine Ankuendigung UEBER das Stueck, nicht das Stueck selbst "
                f"('{text[:80]}...'). In 'inhalt' gehoert der vollstaendige, fertige "
                "Text - jede Ueberschrift, jeder Abschnitt, jedes Wort, das Tino lesen "
                "soll. Kein Verweis auf eine Datei, kein Status, keine Selbstbewertung.")

    #: Woran Jude ein Erzeugnis misst, bevor er es Tino vorlegt.
    #: Deterministisch prüfbare Verbotswörter (Werbedeutsch + Englisch-Ausreißer).
    #: Wortgrenzen, damit "Prozesse" im Claim nicht faelschlich anschlaegt.
    WORTFILTER = re.compile(
        r"\b(l(ö|oe)sung(en)?|effizient(er|este[rns]?)?|optimier\w*|transformier\w*|"
        r"innovativ\w*|benutzerfreundlich\w*|tools?|features?|workflows?|insights?|"
        r"reports?|scores?|templates?|setups?|game.?changer|boost\w*)\b",
        re.IGNORECASE)

    # CHEF_MASSSTAB Punkt 1 verbietet die alten Markennamen ausdruecklich – bislang
    # gab es dafuer, anders als fuer Werbedeutsch, ueberhaupt keine deterministische
    # Rueckfallebene, nur das Urteil des Sprachmodells. Der falsche Firmenname in
    # einem Erzeugnis waere ein schwererer Fehler als jedes Werbewort.
    MARKENFILTER = re.compile(r"\b(autonova|politara)\b", re.IGNORECASE)

    CHEF_MASSSTAB = (
        "0. Auftritt: hochwertig und ruhig, dunkelgruen und Gold auf mattem Schwarz. "
        "Marktgeschrei, Ausrufezeichen-Ketten, Emoji-Teppiche und Rabattsprache sind "
        "Ausschluss (1-2 dezente Emojis sind erlaubt, auf Xing keine; 3-6 Hashtags aus dem Strategie-Pool sind erlaubt) – wir wirken wie eine teure Manufaktur, nicht wie eine Werbeagentur.\n"
        "1. Marke: Nurovelle, 'Building intelligent systems'. 'Autonova' und 'Politara' "
        "duerfen nirgends vorkommen. Von KI zu sprechen ist richtig, aber nie als "
        "Schlagwort ohne einen Ablauf, den der Leser kennt.\n"
        "2. Sprache: durchgehend Deutsch, kein englisches Wort, keine Platzhalter "
        "wie {{name}}, kein abgeschnittener Satz.\n"
        "3. Kein Werbedeutsch: 'Loesung', 'benutzerfreundlich', 'innovativ', "
        "'optimieren', 'auf Ihre Beduerfnisse zugeschnitten' sind Ausschluss.\n"
        "4. Keine erfundenen Zahlen, Kundenstimmen oder Referenzen. AUSNAHME – belegt und erlaubt sind die drei Fallstudien-Werte: API-Latenz -42 %, MTTR -32 %, Kosten -28 %. Platzhalter jeder Art "
        "sind Ausschluss – auch ein Hinweis wie 'vor Veroeffentlichung ersetzen'. Wer eine "
        "Zahl nicht belegen kann, liefert eine Fassung, die ohne sie auskommt.\n"
        "5. Konkreter Nutzen statt Schlagwort – der Empfaenger muss erkennen, "
        "was sich in seinem Alltag aendert.\n"
        "6. Kein Preis in einer Erstansprache.\n"
        "7. Der Text ist vollstaendig und koennte so rausgehen."
    )

    # Strukturierte JSON-Ausgabe der Pipeline-Rollen (Trend Scout/Research/
    # Scriptwriter, Pipeline-Umstellung Phase 1, 05.09.2026): "input" und
    # "output" sind jetzt benannte Vertraege statt Fliesstext-Uebergabe - ein
    # Vorschlag in Prosa ("Hier ist mein Ergebnis...") ist fuer die naechste
    # Stufe der Kette nicht maschinell auswertbar. PIPELINE_SCHEMAS beschreibt
    # je Rolle die Pflichtfelder; _pipeline_schema_fehler prueft ein vorgelegtes
    # 'inhalt' deterministisch dagegen, genau wie WORTFILTER/MARKENFILTER oben.
    #
    # HINWEIS zu redakteur: die Kette hier gilt fuer alle drei Rollen, aber der
    # Redakteur legt nichts mit submit_for_review vor (siehe AUSNAHME VON DER
    # ABNAHME-PFLICHT in _build_agent und den Aufrufer weiter unten:
    # "geprueft = ([] wenn spec['name'] == REDAKTEUR sonst _chefpruefung(...))")
    # - _chefpruefung laeuft fuer ihn also nie. Das redakteur-Schema ist damit
    # unter der heutigen Architektur unerreichbar; es steht trotzdem hier, weil
    # er inhaltlich derselbe Rollentyp ist und sein Ergebnis (an den Auftraggeber
    # zurueckgegeben, nicht selbst vorgelegt) demselben Format folgen soll.
    #: 0-100, ganzzahlig - fuer die *_score-Felder unten.
    _SCORE = "score"
    PIPELINE_SCHEMAS = {
        "scraper": {
            "kind": "array",
            "felder": {
                "topic": str, "viralitaet": _SCORE, "aktualitaet": _SCORE,
                "relevanz": _SCORE, "business": _SCORE, "source": str,
                "publication_date": str,
            },
        },
        "analyst": {
            "kind": "objekt",
            "felder": {
                "topic": str, "summary": str, "facts": list, "sources": list,
                "unknowns": list, "confidence": _SCORE,
            },
        },
        "redakteur": {
            "kind": "objekt",
            "felder": {
                "hook_a": str, "hook_b": str, "hook_c": str, "script": str,
                "cta": str,
            },
        },
    }

    #: Kurzbeschreibung je Rolle fuer die Rueckweisung - dieselbe Praezision
    #: wie die Tagline-Meldung: nicht nur "ungueltig", sondern was genau
    #: gebraucht wird.
    PIPELINE_SCHEMA_TEXT = {
        "scraper": ("ein JSON-Array, jedes Element ein Objekt mit genau: topic, "
                    "viralitaet (0-100), aktualitaet (0-100), relevanz (0-100), "
                    "business (0-100), source, publication_date"),
        "analyst": ("ein JSON-Objekt mit genau: topic, summary, facts (Liste), "
                    "sources (Liste), unknowns (Liste), confidence (0-100)"),
        "redakteur": ("ein JSON-Objekt mit genau: hook_a, hook_b, hook_c, script, cta"),
    }

    @classmethod
    def _pipeline_feld_fehler(cls, objekt, felder: dict) -> str | None:
        if not isinstance(objekt, dict):
            return "ist kein JSON-Objekt"
        # Bislang wurden nur fehlende Pflichtfelder erkannt, nie zusaetzliche -
        # PIPELINE_SCHEMA_TEXT sagt aber ausdruecklich "genau diese Felder"
        # (11.09.2026, Copilot-PR-Review auf PR #10: ein Objekt mit erfundenen
        # Extra-Feldern bestand dieses Gate trotzdem, obwohl die naechste
        # Pipeline-Stufe genau den vereinbarten Vertrag erwartet).
        unbekannt = set(objekt) - set(felder)
        if unbekannt:
            return f"unbekannte(s) Feld(er): {', '.join(sorted(unbekannt))}"
        for feld, art in felder.items():
            if feld not in objekt:
                return f"fehlendes Feld '{feld}'"
            wert = objekt[feld]
            if art == cls._SCORE:
                if not isinstance(wert, int) or isinstance(wert, bool) or not (0 <= wert <= 100):
                    return f"Feld '{feld}' muss eine ganze Zahl von 0 bis 100 sein, nicht {wert!r}"
            elif art is str:
                if not isinstance(wert, str) or not wert.strip():
                    return f"Feld '{feld}' muss nicht-leerer Text sein"
            elif art is list:
                if not isinstance(wert, list):
                    return f"Feld '{feld}' muss eine Liste sein"
        return None

    @classmethod
    def _pipeline_schema_fehler(cls, agent: str, inhalt: str) -> str | None:
        """``None`` wenn ``inhalt`` fuer ``agent`` gueltiges Pipeline-JSON ist,
        sonst ein knapper, konkreter Grund - nach demselben Prinzip wie der
        Tagline-Gate: genau benennen, was fehlt, nicht nur "ungueltig"."""
        schema = cls.PIPELINE_SCHEMAS.get(agent)
        if not schema:
            return None
        try:
            daten = json.loads(inhalt)
        except (TypeError, ValueError) as exc:
            return f"kein gueltiges JSON ({exc})"
        if schema["kind"] == "array":
            if not isinstance(daten, list) or not daten:
                return "erwartet ein nicht-leeres JSON-Array, kein Objekt/Text"
            for i, eintrag in enumerate(daten):
                fehler = cls._pipeline_feld_fehler(eintrag, schema["felder"])
                if fehler:
                    return f"Eintrag {i + 1}: {fehler}"
            return None
        return cls._pipeline_feld_fehler(daten, schema["felder"])

    def __init__(self, feedback_store):
        self._feedback = feedback_store

    def pruefen(self, agent_name: str) -> list[dict]:
        """Jude sieht als Vorgesetzter alles an, bevor es Tino erreicht.

        Laeuft nach dem Lauf des Mitarbeiters, nicht waehrenddessen – er ist
        dann laengst fertig und wartet auf nichts. Was Jude durchlaesst, geht
        auf ``offen`` und erscheint in Tinos Abnahme; was er beanstandet, geht
        als Revision an den Verfasser zurueck und taucht bei Tino nie auf.

        Die Pruefung laeuft ohne Werkzeuge – deshalb darf hier die schnelle
        70B-Stufe ran, die an Werkzeugketten scheitert.
        """
        from services.review import ReviewQueue

        queue = ReviewQueue()
        offene = [v for v in queue.zur_pruefung(limit=20) if v["agent"] == agent_name]
        entschieden = []
        logger.info("pruefen(%s): %s Vorlage(n) in Pruefung - %s.", agent_name, len(offene),
                    ", ".join(f"{v['id']}/{v['art']}/Runde{v.get('runde', 1)}" for v in offene) or "keine")
        for vorlage in offene:
            try:
                voll = queue.zeigen(vorlage["id"])
                # Gesammelte Probleme DIESER Vorlage (14.09.2026 - vorher stoppte
                # jede einzelne Pruefung unten beim ERSTEN Treffer (continue) und
                # meldete ihn allein zurueck. Ein Stueck mit z.B. gleichzeitig
                # Wortfilter-Verstoss UND fehlendem Bild erfuhr vom zweiten
                # Problem erst eine ganze Revisionsrunde spaeter, nachdem das
                # erste behoben war - genau der Mechanismus hinter den
                # beobachteten 30+-Runden-Haengern (Onepager, 12.09.2026: Runde
                # 8 immer noch ohne Layout, weil jede Runde nur EIN Detail
                # gleichzeitig sichtbar wurde). Ab jetzt sammelt jede Pruefung
                # unten ihren Fund hier statt sofort zu entscheiden; erst nach
                # ALLEN Pruefungen wird EINMAL revidiert, mit allen Funden
                # zusammen. Der Selbstdiagnose-Check direkt darunter bleibt
                # bewusst ein sofortiger, eigener Abbruch: er sagt "das falsche
                # Werkzeug benutzt", nicht "inhaltlich nachbessern" - beides in
                # einer Antwort zu vermischen waere verwirrender, nicht klarer.
                probleme: list[dict] = []
                # Selbstdiagnose statt Abnahme-Erzeugnis: team_builder.py's
                # eigene Rolle verbietet das schon laenger ("KEINE ABNAHME-
                # VORLAGE" - ein Bericht UEBER die eigene Taetigkeit gehoert zu
                # report_to_tino, nie zu submit_for_review), nur als Prompt-Text,
                # nirgends erzwungen. Live beobachtet 13./14.09.2026 bei ZWEI
                # verschiedenen Rollen unabhaengig voneinander (social UND
                # scraper legten je eine "Prompt-Diagnose ..." - Titel-Vorlage
                # vor, eine davon sogar doppelt) - genau die Faelle, die
                # team_builder.py selbst schon als Beispiele nennt
                # ("'Prompt-Diagnose', 'Tagesbericht' und 'Outreach-Lauf – X
                # Kontakte geprüft'").
                #
                # WICHTIG (bei der Live-Datenbank direkt geprueft, 14.09.2026):
                # 'Prompt-Diagnose' ist NICHT immer eine Selbstdiagnose -
                # projektleitung legt regelmaessig echte, von Tino abgenommene
                # "Prompt-Diagnose content: ...", "Prompt-Diagnose designer: ..."
                # -Dokumente vor, die eine ANDERE Rolle diagnostizieren - das ist
                # ihre tatsaechliche Qualitaetssicherungsarbeit, kein Bericht
                # ueber die eigene Taetigkeit. Der Unterschied ist nicht der
                # Titel, sondern OB die einreichende Rolle sich selbst zum
                # Gegenstand macht (social ueber social, scraper ueber scraper)
                # oder eine andere Rolle bewertet. 'Tagesbericht' hat dagegen
                # keinen legitimen Gegen-Fall - ein Tagesbericht ist per
                # Definition immer ueber die eigene Taetigkeit.
                titel_pruef = voll["titel"].strip().casefold()
                ist_tagesbericht = titel_pruef.startswith("tagesbericht")
                ist_selbstdiagnose = (titel_pruef.startswith("prompt-diagnose")
                                      and agent_name.casefold() in titel_pruef)
                if ist_tagesbericht or ist_selbstdiagnose:
                    grund = ("Das ist eine Selbstdiagnose/ein Taetigkeitsbericht ueber deine eigene "
                             "Arbeit, kein Kunden-/Abnahme-Erzeugnis - das gehoert zu report_to_tino, "
                             "niemals zu submit_for_review (siehe deine eigene Rolle, Abschnitt "
                             "'KEINE ABNAHME-VORLAGE'). Sende es stattdessen mit report_to_tino.")
                    queue.revision(vorlage["id"], f"Jude: {grund}")
                    self._feedback.lehre_merken(agent_name,
                                      "Ein Bericht/eine Diagnose ueber die eigene Arbeit ist kein "
                                      "Abnahme-Erzeugnis - das meldest du mit report_to_tino, nicht "
                                      "mit submit_for_review.")
                    entschieden.append({"id": vorlage["id"], "urteil": "revision",
                                        "grund": "selbstdiagnose_statt_abnahme"})
                    continue
                # Deterministischer Wortfilter VOR dem Sprachmodell: Der Richter
                # vergab 92 Punkte an Seiten mit "effizienter", "Loesung" und
                # "Tools" (16.08.). Woerter zaehlt man, man erraet sie nicht.
                lesbar = voll.get("inhalt") or ""
                if "<style" in lesbar.lower() or "<html" in lesbar.lower():
                    # Nur was der Besucher liest zaehlt – 'grid-template-columns'
                    # im CSS ist kein Werbedeutsch.
                    lesbar = re.sub(r"<(style|script)\b.*?</\1\s*>", " ", lesbar,
                                    flags=re.S | re.I)
                    lesbar = re.sub(r"<[^>]+>", " ", lesbar)
                # Markennamen-Filter zuerst, vor allem anderen: CHEF_MASSSTAB Punkt 1
                # verbietet 'Autonova'/'Politara' ausdruecklich, aber bislang gab es
                # dafuer keine deterministische Ebene, nur das Sprachmodell-Urteil –
                # der schwerste denkbare Fehler haengt am selben unzuverlaessigen
                # Mechanismus wie ein Werbewort.
                # Kein Runden-Deckel: ein alter Markenname ist keine Ermessensfrage,
                # die nach zwei Runden an Tino durchgereicht werden darf (03.09.2026 -
                # eine bildlose 'grafik' entkam der Prüfung genau ueber diesen Deckel).
                marken_funde = {m.group(0).lower() for m in self.MARKENFILTER.finditer(lesbar)}
                if marken_funde:
                    probleme.append({"code": "markenname",
                                     "text": ("Alte(r) Markenname(n) im Text gefunden: "
                                              + ", ".join(sorted(marken_funde)) + ". Es gibt nur Nurovelle."),
                                     "lehre": ("Alte Markennamen (Autonova, Politara) duerfen nirgends "
                                              "vorkommen – es gibt nur Nurovelle.")})
                # Strukturierte JSON-Ausgabe (Pipeline-Umstellung Phase 1,
                # 05.09.2026): Trend Scout/Research/Scriptwriter tauschen
                # untereinander benannte Datenformate aus, keine Prosa - siehe
                # PIPELINE_SCHEMAS oben. Deterministisch, wie MARKENFILTER davor:
                # ein Vorschlag in Fliesstext ("Hier ist meine Recherche...")
                # ist fuer die naechste Stufe nicht auswertbar und wird genauso
                # zurueckgewiesen wie ein Markenname. LAEUFT VOR dem Platzhalter-
                # Filter unten, nicht danach: ein echtes JSON-Array wie
                # '["Fakt 1", "Fakt 2"]' erfuellt selbst das Muster fuer einen
                # nicht ausgefuellten Klammer-Platzhalter (gemessen beim Bau
                # dieses Gates, 05.09.2026 - eine gueltige 'facts'-Liste im
                # Research Brief loeste faelschlich den Platzhalter-Filter aus).
                # Deshalb entscheidet dieses Gate zuerst, und schemakonformes
                # JSON ueberspringt den Platzhalter-Filter gleich mit (siehe dort).
                if voll["agent"] in self.PIPELINE_SCHEMAS:
                    schema_fehler = self._pipeline_schema_fehler(voll["agent"], lesbar)
                    if schema_fehler:
                        probleme.append({"code": "pipeline_json",
                                         "text": (f"Kein gueltiges strukturiertes JSON: {schema_fehler}. "
                                                  f"Erwartet wird {self.PIPELINE_SCHEMA_TEXT.get(voll['agent'], '')} "
                                                  f"- kein Fliesstext, keine Vorrede, nur das JSON selbst."),
                                         "lehre": ("Das Ergebnis wird als strukturiertes JSON nach dem "
                                                  "vorgegebenen Format vorgelegt, nicht als Fliesstext oder "
                                                  "Vorschlag in Prosa - die naechste Stufe der Kette liest "
                                                  "es maschinell weiter.")})
                # Deterministisch, wie der Wortfilter: eckige Klammern oder doppelte
                # geschweifte Klammern mit Text drin sind so gut wie nie Absicht,
                # sondern ein nicht ausgefuellter Platzhalter, der als fertig
                # vorgelegt wurde (Renate legte "[Titel des Beitrags]"/"[Der
                # aktualisierte Inhalt...]" als fertige Revision vor, 03.09.2026 -
                # ihre eigene Rolle verbietet das ausdruecklich, hielt sie aber nicht
                # auf; CHEF_MASSSTAB Punkt 2 nennt "{{name}}" als Beispiel). Markdown-
                # Links "[Text](url)" sind ausgenommen. Pipeline-JSON-Rollen sind
                # ausgenommen: ihr Inhalt ist per Definition ein JSON-Array/-Objekt
                # mit eckigen/geschweiften Klammern, das obige Gate hat es bereits
                # gegen sein eigenes Schema geprueft, bevor wir hier ankommen.
                platzhalter = ([] if voll["agent"] in self.PIPELINE_SCHEMAS else
                               [m.group(0) for m in re.finditer(r"\[[^\[\]\n]{2,80}\]|\{\{[^{}\n]{1,60}\}\}", lesbar)
                                if not lesbar[m.end():m.end() + 1] == "("])
                if platzhalter:
                    probleme.append({"code": "platzhalter",
                                     "text": ("Unausgefüllte Platzhalter in eckigen Klammern: "
                                              + "; ".join(platzhalter[:5])
                                              + ". Mit echtem Inhalt ersetzen, keine Klammer-Platzhalter vorlegen."),
                                     "lehre": ("Erzeugnisse mit unausgefüllten Platzhaltern in eckigen "
                                              "Klammern (z. B. '[Titel des Beitrags]') gelten nicht als "
                                              "fertig – erst wirklich schreiben, dann vorlegen.")})
                # URLs koennen legitime Fremdwoerter im Pfad tragen (z. B.
                # ".../new-tools-and-pricing") - das ist eine zitierte Adresse,
                # keine Wortwahl des Verfassers, und laesst sich nicht "auf
                # Deutsch umformulieren". Ohne den Ausschluss blockierte eine
                # echte Quellenangabe den Wortfilter (scraper, Pipeline-Pilot,
                # 05.09.2026: 'tools' stammte ausschliesslich aus einer
                # zitierten Cloud-Wars-URL im 'source'-Feld; der Lauf danach in
                # eine 40x-read_project_file-Schleife, weil er nicht wusste,
                # wie er einer URL gehorchen sollte, bis der Schritt-Deckel griff).
                lesbar_ohne_urls = re.sub(r"https?://\S+", " ", lesbar)
                funde = {t[0].lower() if isinstance(t, tuple) else t.lower()
                         for t in self.WORTFILTER.findall(lesbar_ohne_urls)}
                funde = {f for f in funde if f}
                if funde:
                    # Immer derselbe, verallgemeinerte Lehre-Text statt der konkreten
                    # Trefferliste: sonst zaehlte "insights, tool" als andere Lehre als
                    # "insights, reports, tool" und dieselbe Angewohnheit fragmentierte
                    # sich in mehrere Eintraege mit je anzahl=1, statt sich zu einer
                    # starken Lehre zu summieren (gemessen: engineer, drei separate
                    # Eintraege fuer denselben Fehler).
                    probleme.append({"code": "wortfilter",
                                     "text": ("Wortfilter: verbotene/englische Woerter im Text: "
                                              + ", ".join(sorted(funde)[:10])
                                              + ". Ersetze sie durch deutsche, konkrete Formulierungen."),
                                     "lehre": ("Wortfilter schlägt wiederholt an: keine englischen "
                                              "Marketing-Woerter/Anglizismen (z. B. insights, tool, "
                                              "report, optimierung, loesung) – immer deutsche, "
                                              "konkrete Formulierungen statt Werbedeutsch.")})
                # Deterministisch VOR dem Sprachmodell, wie der Wortfilter: eine
                # "grafik"-Vorlage ohne echte Bilddatei ist eine Beschreibung,
                # kein Bild – die PREMIUM-MASSSTAB-Regel in BRAND_BRIEF allein
                # wurde ignoriert (Heike legte ein Text-Konzept als 'grafik' vor,
                # quelle='', 03.09.2026). Das reicht kein Sprachmodell-Urteil,
                # das laesst sich zaehlen. Gilt auch, wenn Heike unter einer
                # anderen Art (z. B. 'sonstiges') vorlegt: ihre eigene Rolle
                # schreibt ausschliesslich art='grafik' vor, ein anderes Label
                # ist selbst schon die Umgehung dieser Pruefung (gemessen
                # 04.09.2026 - dieselbe Bild-Beschreibung ohne Datei, diesmal
                # als 'sonstiges' statt 'grafik' vorgelegt).
                # 'post' (social) und die Onepager-Heuristik (content) standen
                # HIER frueher ebenfalls in dieser Bedingung - RUECKGAENGIG
                # gemacht 11.09.2026 (Copilot-PR-Review auf PR #10): beide
                # Rollen legen ihren Text/ihre Gliederung seit der Arbeitsteilungs-
                # Korrektur vom 07.09.2026 IMMER ZUERST vor, quelle=Notion-URL,
                # OHNE Bild - Heike/designer erstellt das Bild danach als EIGENE,
                # SEPARATE 'grafik'-Vorlage (eigene Zeile, eigene review_id),
                # nicht als Ergaenzung derselben Zeile. Diese Bedingung hier
                # prueft aber genau EINE Zeile - sie sah social/contents Text-
                # Zeile nie mit Bild, weil das Bild strukturell nie dort landet,
                # und wies darum JEDE einzelne korrekte Erstvorlage seit
                # 07.09.2026 automatisch als 'kein Bild' zurueck. Designers
                # EIGENE 'grafik'-Zeile (agent=='designer' unten) traegt die
                # eigentliche Bildpflicht bereits korrekt - ob zu einem Post/
                # Onepager tatsaechlich ein Bild entsteht, ist Renates
                # RUECKSTAND-Zaehlung (eigener Rollenabschnitt: "Heike fuer
                # Bildmotive") vorbehalten, nicht dieser Pro-Zeile-Pruefung.
                if voll["art"] == "grafik" or voll["agent"] == "designer":
                    quelle_bild = str(voll.get("quelle") or "")
                    # Bis 04.09.2026 pruefte dieses Tor die Zeichenkette, nicht
                    # die Datei: ein korrekt geschriebenes 'Infografik_2.png'
                    # genuegte, obwohl die Datei nie existierte – 41 Vorlagen
                    # kamen so durch. Jetzt zaehlt nur eine Datei auf der Platte.
                    hat_bild = bool(self._bilddateien(quelle_bild))
                    if not hat_bild:
                        genannt = re.search(r"\.(png|jpe?g|webp|gif|svg)(\?|$|,)", quelle_bild, re.I)
                        grund = ("Keine Bilddatei vorgelegt: 'grafik' braucht ein mit generate_image "
                                 "erzeugtes Bild samt Dateipfad in quelle, keine Text-Beschreibung des "
                                 "geplanten Motivs.")
                        if genannt:
                            grund = (f"Die angegebene Bilddatei existiert nicht: {quelle_bild[:120]}. "
                                     f"Einen Dateinamen hinzuschreiben erzeugt kein Bild – erst "
                                     f"generate_image aufrufen, dann den entstandenen Pfad vorlegen.")
                        probleme.append({"code": "kein_bild", "text": grund,
                                         "lehre": ("Eine 'grafik'-Vorlage ohne echte Bilddatei wird nicht "
                                                  "angenommen – erst generate_image aufrufen und den "
                                                  "Dateipfad als quelle angeben, dann vorlegen.")})
                # Text ohne passendes Bild/Layout: mehrere Rollen legen ihren Text
                # bewusst ZUERST vor, ohne Bild (art='post' bei social - IMMER
                # bildgefuehrt, siehe ihre eigene Rolle: "if there is a linkedin
                # post there has to be a strong catching visual image"; art=
                # 'dokument' bei content, aber NUR wenn der Titel einen Onepager
                # markiert - Blog-Artikel/Whitepaper/Newsletter bleiben bewusst
                # reiner Text und sind hier NICHT gemeint). Heike/designer legt
                # das eigentliche Bild/Layout danach als EIGENE 'grafik'-Vorlage
                # mit demselben Titel vor. Dafuer gab es bisher keine Pruefung:
                # der reine Text erreichte Tinos Abnahme, als waere er bereits
                # das fertige Stueck - "nicht mal fuer das brauchbar, wofuer es
                # gemacht wurde" (12.09.2026, ein Onepager stand bei Runde 8,
                # immer noch ohne Layout, nur Ueberarbeitungen desselben
                # Fliesstexts; Tino: "i guess thats a problem on any tool for
                # image generation no matter if story onepager or post" - daher
                # hier fuer 'post' UND Onepager-'dokument' gemeinsam behandelt,
                # nicht nur fuer Onepager). Deterministisch statt Sprachmodell-
                # Urteil, weil zaehlbar: existiert eine passende 'grafik'-Vorlage
                # von designer mit demselben Titel? Der Text selbst braucht
                # dafuer keine Aenderung - die Revision hier ist ein Warten auf
                # Heike, keine Beanstandung an die vorlegende Rolle.
                # 'post' ist keine einzige Form - Nurovelles eigene Notion-
                # Struktur (Feld 'Post-Typ') unterscheidet Text/Karussell/
                # Story/Reel, jede mit anderer Bild-Anforderung. Bis 13.09.2026
                # behandelte dieses Tor jeden 'post' gleich (genau eine
                # passende 'grafik'-Zeile) - falsch fuer Karussell (braucht
                # mehrere Bilder, eins pro Folie) und fuer Reel unerfuellbar
                # (ein Skript/Storyboard-Text IST hier das fertige Stueck; es
                # gibt in diesem System kein Werkzeug, das ein Video erzeugt -
                # ein Reel auf ein Bild zu pruefen haette es strukturell nie
                # bestehen lassen koennen).
                post_typ = str(voll.get("post_typ") or "").strip().casefold()
                ist_reel = voll["art"] == "post" and post_typ == "reel"
                ist_karussell = voll["art"] == "post" and post_typ == "karussell"
                ist_post_ohne_bild = (voll["art"] == "post" and voll["agent"] != "designer"
                                     and not ist_reel)
                ist_onepager_ohne_layout = (voll["art"] == "dokument" and voll["agent"] == "content"
                                            and "onepager" in voll["titel"].lower())
                if ist_post_ohne_bild or ist_onepager_ohne_layout:
                    passende = [g for g in queue.liste(status="alle", art="grafik", limit=200)
                               if g["agent"] == "designer" and _titel_passt(g["titel"], voll["titel"])]
                    # 'folien' (13.09.2026, Stufe 5 der strukturierten Pipeline)
                    # traegt die tatsaechliche Folienzahl - exakter Abgleich
                    # statt der vorherigen "mindestens 2"-Schaetzung. Fehlt
                    # 'folien' (aeltere Zeile, noch vor dieser Aenderung
                    # angelegt, oder das Feld einfach nicht mitgegeben), bleibt
                    # die alte Schaetzung als Rueckfall.
                    if ist_karussell:
                        try:
                            eigene_folien = json.loads(voll.get("folien") or "[]")
                        except (TypeError, ValueError):
                            eigene_folien = []
                        mindestanzahl = len(eigene_folien) if eigene_folien else 2
                    else:
                        mindestanzahl = 1
                    if len(passende) < mindestanzahl:
                        if ist_onepager_ohne_layout:
                            art_bezeichnung = "Onepager"
                        elif ist_karussell:
                            art_bezeichnung = f"Karussell (erst {len(passende)}/{mindestanzahl} Folienbilder)"
                        else:
                            art_bezeichnung = "Beitrag"
                        probleme.append({"code": "kein_passendes_bild",
                                         "text": (f"Kein Bild/Layout vorhanden: ein {art_bezeichnung} ist "
                                                  f"ohne das von Heike/designer erzeugte Bild (gleicher "
                                                  f"Titel, art='grafik') noch nicht fertig - reiner Text "
                                                  f"ist noch kein fertiges Stueck. Der Text selbst muss "
                                                  f"dafuer nicht geaendert werden; pruefe per "
                                                  f"inform_colleague, ob Heike informiert wurde, und warte "
                                                  f"auf ihre Vorlage."), "lehre": None})
                # hook/cta (13.09.2026, Stufe 5 der strukturierten Pipeline):
                # beide werden jetzt einzeln benannt statt nur irgendwo im
                # freien Fliesstext von 'inhalt' vergraben zu stehen - macht
                # sie einzeln pruefbar, statt auf das Sprachmodell-Urteil
                # angewiesen zu sein. Nur eine Konsistenzpruefung, keine
                # Pflicht: fehlen sie (aeltere Zeilen, oder ein Format ohne
                # festen Hook/CTA), greift hier nichts.
                if voll["art"] == "post" and voll["agent"] != "designer":
                    hook = str(voll.get("hook") or "").strip()
                    inhalt_pruef = str(voll.get("inhalt") or "")
                    if hook and hook.casefold() not in inhalt_pruef[:max(250, len(hook) + 50)].casefold():
                        probleme.append({"code": "hook_inkonsistent",
                                         "text": (f"Der angegebene Hook '{hook[:80]}' steht nicht am "
                                                  f"Anfang von 'inhalt' - hook muss der tatsaechliche "
                                                  f"Beitragsanfang sein, keine separate Notiz daneben."),
                                         "lehre": None})
                    cta = str(voll.get("cta") or "").strip()
                    if cta:
                        from services.marke import HAUPT_CTA
                        if cta.casefold() != HAUPT_CTA.casefold():
                            probleme.append({"code": "cta_abweichend",
                                             "text": (f"CTA '{cta}' weicht vom freigegebenen Haupt-CTA ab - "
                                                      f"wortgleich '{HAUPT_CTA}' verwenden, nicht "
                                                      f"umformulieren (Sekundaer-CTAs nur wortgleich aus "
                                                      f"austausch/an-team/09_monetarisierung.md, sonst "
                                                      f"weglassen)."),
                                             "lehre": ("Der Haupt-CTA ist ein fester Wortlaut, kein "
                                                      "Vorschlag zum Umformulieren - immer wortgleich "
                                                      "uebernehmen.")})
                        elif cta.casefold() not in inhalt_pruef.casefold():
                            probleme.append({"code": "cta_inkonsistent",
                                             "text": (f"Die angegebene CTA '{cta}' taucht im vorgelegten "
                                                      f"Text gar nicht auf - cta muss die tatsaechliche "
                                                      f"CTA-Zeile im Beitrag sein."), "lehre": None})
                # HTML-Vorlagen von engineer: die Tagline wird wiederholt aus dem
                # Gedaechtnis angenaehert statt wortgleich uebernommen. Verifizierte
                # Quelle ist austausch/an-team/vorlagen/nurovelle/launchpost.pdf
                # (bei 300 dpi geprueft, 05.09.2026) - dort steht "Building
                # intelligent systems": Grossbuchstabe nur bei "Building", "intelligent"
                # und "systems" klein, mit 's' am Ende. Die Live-Seite (homepage/index.html)
                # ist NICHT die massgebliche Quelle (Tinos ausdrueckliche Festlegung) und
                # weicht ab ("Building Intelligent Systems", faelschlich grossgeschrieben)
                # - diese Pruefung akzeptierte bis 05.09.2026 genau diese falsche Schreibweise
                # und hätte die tatsaechlich korrekte zurueckgewiesen. Eindeutiger
                # String-Vergleich, kein Ermessen.
                if voll["agent"] == "engineer" and voll["art"] == "dokument":
                    inhalt_pruef = voll.get("inhalt") or ""
                    gefunden = re.search(r"building intelligent systems?\b", inhalt_pruef, re.I)
                    if gefunden and gefunden.group(0) != "Building intelligent systems":
                        probleme.append({"code": "tagline_falsch",
                                         "text": (f"Falsche Tagline-Schreibweise gefunden: "
                                                  f"'{gefunden.group(0)}'. Wortgleich 'Building intelligent "
                                                  f"systems' verwenden (kleines 'i' bei intelligent, "
                                                  f"kleines 's' bei systems, mit 's' am Ende) - aus "
                                                  f"austausch/an-team/vorlagen/nurovelle/launchpost.pdf "
                                                  f"kopieren, nicht aus dem Gedaechtnis schreiben oder von "
                                                  f"der Live-Seite uebernehmen."),
                                         "lehre": ("Die Tagline wird wortgleich aus der echten Vorlage "
                                                  "kopiert ('Building intelligent systems', aus "
                                                  "launchpost.pdf), nicht angenaehert, grossgeschrieben "
                                                  "oder von der Live-Seite uebernommen.")})
                # Deterministisch, wie der Wortfilter: eine 'email' unter einer
                # Mindestlaenge ist keine E-Mail, nur die CTA-Zeile ohne Anrede/Text
                # (Tom/sequencer legte 52x nur "Kostenlose KI-Potenzialanalyse", 30
                # Zeichen, als 'email' vor, 03./04.09.2026 - das laesst sich zaehlen,
                # kein Sprachmodell-Urteil noetig).
                if voll["art"] == "email":
                    email_text = (voll.get("inhalt") or "").strip()
                    if len(email_text) < 100:
                        probleme.append({"code": "email_zu_kurz",
                                         "text": (f"E-Mail zu kurz ({len(email_text)} Zeichen) - das ist "
                                                  f"keine E-Mail, nur eine Zeile. Mit write_copy einen "
                                                  f"echten Text mit Anrede, Inhalt und Grussformel erzeugen "
                                                  f"lassen, dann vorlegen."),
                                         "lehre": ("Eine 'email'-Vorlage unter 100 Zeichen wird nicht "
                                                  "angenommen - erst write_copy fuer einen echten Text "
                                                  "beauftragen, dann vorlegen.")})
                    else:
                        # Dupliktat: dieselbe E-Mail wortgleich fuer mehrere Kontakte
                        # vorgelegt statt pro Kontakt personalisiert (Tom legte denselben
                        # generischen Text 12x identisch vor, 04.09.2026). Nur relevant,
                        # wenn die Laenge schon passt - eine bereits zu kurze E-Mail
                        # zusaetzlich auf Duplikate zu pruefen waere doppelte Meldung
                        # fuer denselben Kern-Fehler.
                        doppel = queue.anzahl_wortgleich(voll["agent"], "email", vorlage["id"],
                                                         voll.get("inhalt") or "")
                        if doppel:
                            probleme.append({"code": "email_duplikat",
                                             "text": (f"Wortgleiche E-Mail liegt bereits {doppel}x vor - "
                                                      f"jede E-Mail braucht eigenen, auf den jeweiligen "
                                                      f"Empfaenger zugeschnittenen Text, kein "
                                                      f"Wiederverwenden desselben Entwurfs."),
                                             "lehre": ("Dieselbe E-Mail wortgleich fuer mehrere Kontakte "
                                                      "vorzulegen wird nicht angenommen - pro Kontakt "
                                                      "einzeln bei write_copy Empfaenger/Branche/"
                                                      "Taetigkeit angeben.")})
                # Alle oben gesammelten Probleme jetzt GEMEINSAM zurueckmelden -
                # eine einzige Revision mit allen Funden, nicht eine pro Runde
                # (siehe Kommentar bei 'probleme = []' oben fuer die Begruendung).
                if probleme:
                    if len(probleme) == 1:
                        grund = probleme[0]["text"]
                    else:
                        nummeriert = "\n".join(f"{i+1}. {p['text']}" for i, p in enumerate(probleme))
                        grund = f"{len(probleme)} Probleme gefunden - alle beheben, nicht nur eines:\n{nummeriert}"
                    queue.revision(vorlage["id"], f"Jude: {grund}")
                    # Reihenfolge erhalten, aber keine Lehre doppelt merken - ein
                    # Stueck mit zwei Wortfilter-Treffern (kaeme hier nicht vor,
                    # da wortfilter nur einmal prueft, aber allgemein robust)
                    # soll nicht zweimal dieselbe Lehre zaehlen.
                    for lehre in dict.fromkeys(p["lehre"] for p in probleme if p.get("lehre")):
                        self._feedback.lehre_merken(agent_name, lehre)
                    try:
                        from services.notifications import NotificationService
                        NotificationService().create(
                            "revision", f"Revision ({len(probleme)} Problem(e)): {voll['titel'][:70]}",
                            grund[:200])
                    except Exception:
                        pass
                    entschieden.append({"id": vorlage["id"], "urteil": "revision",
                                        "grund": ",".join(p["code"] for p in probleme)})
                    continue
                # Projektleitungs eigene Vorlagen (z.B. Prompt-Diagnose-Dokumente)
                # koennen nicht auf sie selbst als Pruefinstanz warten - zirkulaer.
                # Sie ist von der aktiven Pruefung ausgenommen wie der Redakteur
                # vom Vorlegen: die deterministischen Gates oben gelten weiter
                # unveraendert fuer sie, aber danach direkt durch.
                if agent_name == self.PROJEKTLEITUNG:
                    queue.freigeben(vorlage["id"], "Automatisch freigegeben – "
                                    "Projektleitung ist selbst die Pruefinstanz.")
                    entschieden.append({"id": vorlage["id"], "urteil": "freigabe"})
                    continue
                # Kein automatisches Urteil mehr ab hier (04.09.2026 - Jude raus
                # aus der Pruefung, das uebernimmt Projektleitung aktiv ueber
                # pruefungsliste()/pruefung_entscheiden()). Was die deterministischen
                # Gates oben besteht, bleibt einfach auf 'pruefung' stehen - das
                # ist kein Fehlerfall, das ist der neue Normalzustand: es wartet.
                #
                # Die alte Revisionsbremse (Runde >= 3 -> automatischer Durchlass
                # "mit Vorbehalt") faellt als Automatismus weg, nicht als Konzept:
                # runde steht bereits in pruefungsliste()'s Ausgabe, Projektleitungs
                # Rolle bekommt die Anweisung, Runde-3+-Faelle bewusst zu entscheiden
                # statt neue Einwaende nachzuschieben - dieselbe Absicht (keine
                # endlose Rueckweisungsschleife), aber als Urteil einer echten
                # Pruefinstanz statt als blinder Bypass.
                #
                # Bis 10.09.2026 war dieser Fall (alle deterministischen Gates
                # bestanden) komplett stumm - kein Log, kein Eintrag in
                # entschieden. Ein Social-Post ohne Bild kam so ungeklaert durch
                # (b6a86c63df28, 10.09.2026) und liess sich im Nachhinein nicht
                # rekonstruieren: kein Log zeigte, welche Gates ueberhaupt liefen.
                # Ab jetzt wird jeder Durchlass explizit protokolliert, damit ein
                # zweiter Fall sofort erklaerbar ist statt erneut Stunden Suche
                # zu kosten.
                logger.info("pruefen(%s): %s alle deterministischen Gates bestanden, "
                            "bleibt auf 'pruefung' (wartet auf Projektleitung).",
                            agent_name, vorlage["id"])
                entschieden.append({"id": vorlage["id"], "urteil": "gates_bestanden"})
            except Exception as exc:
                # Fail-closed, nicht fail-open: ein Fehler IM Gate ist kein Grund,
                # das Gate zu umgehen - genau das tat dieser Block bis 11.09.2026
                # (automatisches freigeben() bei jeder Exception, egal welcher).
                # Ein Social-Post ohne Bild (b6a86c63df28, 10.09.2026) blieb dadurch
                # unerklaerbar: kein Log zeigte, ob ein Gate-Fehler die Ursache war,
                # weil der Fehlerfall selbst zur automatischen Freigabe fuehrte statt
                # zu einem sichtbaren Halt. Bleibt jetzt auf 'pruefung' stehen wie
                # jeder andere bestandene/unentschiedene Fall auch - Projektleitung
                # sieht es ueber pruefungsliste(), Tino verliert nichts unbemerkt.
                logger.warning("Chefpruefung fehlgeschlagen (%s): %s - bleibt auf 'pruefung'.",
                                vorlage["id"], exc)
                try:
                    from services.notifications import NotificationService
                    NotificationService().create("fehler",
                                                 f"Pruefung fehlgeschlagen: {vorlage.get('titel', vorlage['id'])[:70]}",
                                                 str(exc)[:200])
                except Exception:
                    pass
                entschieden.append({"id": vorlage["id"], "urteil": "gate_fehler"})
        if entschieden:
            logger.info("pruefen(%s) fertig: %s.", agent_name,
                        "; ".join(f"{e['id']}={e['urteil']}" + (f"({e['grund']})" if e.get('grund') else "")
                                  for e in entschieden))
        return entschieden
