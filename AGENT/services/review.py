"""Abnahme fertiger Arbeitsergebnisse — ohne den Mitarbeiter aufzuhalten.

Abzugrenzen von :mod:`services.confirmations`: jene Warteschlange **blockiert**
eine Aktion, bis Tino zustimmt (E-Mail senden, Datei löschen, Code pushen). Hier
geht es um etwas anderes — ein Mitarbeiter meldet ein fertiges Erzeugnis zur
Abnahme und **arbeitet sofort weiter**. Das Ergebnis liegt bei Tino, nicht beim
Agenten; es geht ihn erst wieder etwas an, wenn eine Revision zurückkommt.

Ablauf — Jude ist Chef und sieht alles vor Tino:

1. Mitarbeiter meldet fertig  ->  ``vorlegen()``   (Status ``pruefung``)
2. Jude prüft als Vorgesetzter:
   ``freigeben()``  -> Status ``offen``     (jetzt erst bei Tino)
   ``revision()``   -> Status ``revision``  (zurück an den Mitarbeiter)
3. Tino nimmt ab              ->  ``abnehmen()``  (Status ``abgenommen``)
   oder fordert Überarbeitung ->  ``revision()``
4. Beim nächsten Lauf sieht der Mitarbeiter seine offenen Revisionen im
   Systemprompt und arbeitet sie ab.

Tinos Liste zeigt ausschließlich ``offen`` — was Jude zurückgewiesen hat,
erreicht ihn gar nicht erst.

Nichts hiervon veröffentlicht oder versendet etwas — das bleibt Tinos Sache.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone

from services.database import connection

# offene_gleiche() (weiter unten) verglich Titel bis 14.09.2026 nur per
# lower() - exaktes Byte-fuer-Byte-Match. Live beobachtet: dieselbe "GPT-6
# Astra"-Post-Idee existierte als DREI voellig getrennte Zeilen ueber drei
# Tage, weil der Bindestrich in "GPT-6" mal ein gewoehnlicher Bindestrich
# (U+002D), mal ein Non-Breaking-Hyphen (U+2011) war, und weil eine Zeile
# manuell "(Runde 23)" an den Titel angehaengt bekam, um die Rundenzahl
# selbst mitzuzaehlen, statt sich auf die echte runde-Spalte zu verlassen.
# Jede so entstandene "neue" Zeile begann bei runde=1, verlauf='' - komplett
# ohne die Historie/verlauf der vorherigen Versuche, obwohl inhaltlich
# dieselbe Sache gemeint war (der Mechanismus hinter den beobachteten
# 23-/26-Runden-Haengern war darum oft gar nicht "26 echte Runden", sondern
# mehrere unabhaengige Neustarts bei je 1, die einander nie sahen).
_TITEL_BINDESTRICHE = str.maketrans({
    "‐": "-", "‑": "-", "‒": "-", "–": "-",
    "—": "-", "―": "-", "−": "-",
})
_RUNDE_ANHANG = re.compile(r"\s*[\(\[]\s*runde\s*\d+\s*[\)\]]\s*$", re.IGNORECASE)


def _titel_normalisiert(titel: str) -> str:
    text = str(titel).translate(_TITEL_BINDESTRICHE)
    text = text.replace(" ", " ").replace("\xa0", " ")
    text = _RUNDE_ANHANG.sub("", text)
    return re.sub(r"\s+", " ", text).strip().casefold()

#: Was ein Mitarbeiter vorlegen kann.
ARTEN = {"post", "email", "newsletter", "sequenz", "dokument", "recherche",
         "grafik", "sonstiges"}

#: Diese vier Ampeln stehen im Cockpit immer da, auch mit 0 – sie sollen rot
#: leuchten, nicht verschwinden. Alle übrigen Arten bekommen eine Ampel, sobald
#: etwas von ihnen offen ist (siehe ``offen_nach_art``); vorher wären es acht
#: Lampen, von denen die Hälfte dauerhaft aus ist.
COCKPIT_ARTEN = ("grafik", "post", "email", "newsletter")


class ReviewQueue:
    #: Ab dieser Rundenzahl gilt ein Stueck als moeglicherweise strukturell
    #: festgefahren, nicht mehr als normale Qualitaetsverbesserung unterwegs.
    #: Die Modell-Eskalation (team_builder.py, ab Runde 3) bekommt bis hierher
    #: reichlich Gelegenheit, ein echtes Qualitaetsproblem zu loesen - bleibt
    #: ein Stueck trotzdem hier, ist mit hoher Wahrscheinlichkeit KEIN
    #: Qualitaetsproblem mehr die Ursache, denn ein staerkeres Modell kann
    #: eine kaputte deterministische Pruefung oder einen Titel-Mismatch
    #: zwischen zwei Rollen nicht "wegloesen", egal wie gut es schreibt. Live
    #: beobachtet 15.09.2026: ein Onepager erreichte Runde 84, weil das
    #: Bild-Pflicht-Gate ein laengst fertiges Bild wegen abweichender
    #: Titel-Schreibweise nie erkannte - kein Modell haette das je geloest,
    #: und niemand bemerkte es, weil nichts ausserhalb der normalen
    #: Revisions-Benachrichtigung darauf hinwies.
    STAU_SCHWELLE = 15

    _ENSURED_LOCK = threading.Lock()
    _ENSURED_DBS: set[str] = set()

    @classmethod
    def _ensure(cls) -> None:
        from services.database import DB_PATH
        db_key = str(DB_PATH)
        with cls._ENSURED_LOCK:
            if db_key in cls._ENSURED_DBS:
                return
            with connection() as db:
                db.execute("""CREATE TABLE IF NOT EXISTS reviews(
                    id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
                    agent TEXT NOT NULL, person TEXT,
                    art TEXT NOT NULL, titel TEXT NOT NULL,
                    inhalt TEXT NOT NULL DEFAULT '', quelle TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'offen',
                    anmerkung TEXT NOT NULL DEFAULT '',
                    verlauf TEXT NOT NULL DEFAULT '',
                    score INTEGER,
                    entschieden_am TEXT, runde INTEGER NOT NULL DEFAULT 1)""")
                spalten = [z[1] for z in db.execute("PRAGMA table_info(reviews)")]
                def _safe_alter(col: str, decl: str) -> None:
                    try:
                        db.execute(f"ALTER TABLE reviews ADD COLUMN {col} {decl}")
                    except sqlite3.OperationalError as exc:
                        if "duplicate column name" not in str(exc).lower():
                            raise

                if "verlauf" not in spalten:
                    _safe_alter("verlauf", "TEXT NOT NULL DEFAULT ''")
                if "score" not in spalten:
                    _safe_alter("score", "INTEGER")
                if "entschieden_von" not in spalten:
                    _safe_alter("entschieden_von", "TEXT NOT NULL DEFAULT ''")
                if "verfasst_von" not in spalten:
                    _safe_alter("verfasst_von", "TEXT NOT NULL DEFAULT ''")
                if "post_typ" not in spalten:
                    _safe_alter("post_typ", "TEXT NOT NULL DEFAULT ''")
                if "hook" not in spalten:
                    _safe_alter("hook", "TEXT NOT NULL DEFAULT ''")
                    _safe_alter("cta", "TEXT NOT NULL DEFAULT ''")
                    _safe_alter("folien", "TEXT NOT NULL DEFAULT ''")
                db.execute("CREATE INDEX IF NOT EXISTS idx_reviews_status ON reviews(status)")
                db.execute("CREATE INDEX IF NOT EXISTS idx_reviews_agent ON reviews(agent)")
                db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_reviews_offen_dedup
                    ON reviews(agent, art, titel COLLATE NOCASE)
                    WHERE status IN ('pruefung','revision','offen') AND art != 'grafik'""")
            cls._ENSURED_DBS.add(db_key)

    def __init__(self):
        self._ensure()

    # ---------------------------------------------------------- Mitarbeiter

    def vorlegen(self, agent: str, art: str, titel: str, inhalt: str = "",
                 quelle: str = "", person: str | None = None, post_typ: str = "",
                 verfasst_von: str = "", hook: str = "", cta: str = "",
                 folien: list[str] | None = None) -> dict:
        """Ein fertiges Erzeugnis zur Abnahme melden. Blockiert nicht.

        ``post_typ`` (nur fuer art='post' relevant: 'Text'/'Karussell'/
        'Story'/'Reel'/'Umfrage', siehe Notion-Feld 'Post-Typ') legt fest,
        welche Bild-Pflicht-Regel im Gate greift - ohne dieses Feld liess
        sich ein Karussell (mehrere Bilder noetig) nicht von einem Reel
        (Video, kein Bild moeglich) unterscheiden.

        ``verfasst_von`` haelt fest, wer den Text tatsaechlich geschrieben hat,
        falls das vom einreichenden ``agent`` abweicht (Ghostwriting ueber
        write_copy) - leer, wenn beide identisch sind.

        ``hook``/``cta``/``folien`` (nur art='post'): der Hook (erste Zeile)
        und die CTA-Zeile einzeln benannt statt nur irgendwo in ``inhalt``
        vergraben - macht beide einzeln pruefbar (Gate: Hook vorhanden, CTA
        wortgleich mit marke.HAUPT_CTA). ``folien`` (nur Karussell) ist die
        Liste der einzelnen Folientexte als JSON gespeichert - macht die
        Bild-Anzahl-Pruefung im Gate exakt statt nur "mindestens 2"."""
        art = str(art).strip().lower()
        if art not in ARTEN:
            raise ValueError(f"Art muss eine von {sorted(ARTEN)} sein.")
        titel = str(titel).strip()
        if not titel:
            raise ValueError("Ohne Titel kann Tino nichts abnehmen.")
        eintrag_id = uuid.uuid4().hex[:12]
        folien_json = json.dumps([str(f).strip() for f in folien if str(f).strip()]) if folien else ""
        try:
            with connection() as db:
                db.execute(
                    "INSERT INTO reviews(id,created_at,agent,person,art,titel,inhalt,quelle,status,"
                    "post_typ,verfasst_von,hook,cta,folien) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (eintrag_id, datetime.now(timezone.utc).isoformat(), agent, person,
                     art, titel[:300], str(inhalt)[:12000], str(quelle)[:500], "pruefung",
                     str(post_typ).strip()[:30], str(verfasst_von).strip()[:40],
                     str(hook).strip()[:300], str(cta).strip()[:200], folien_json))
        except sqlite3.IntegrityError:
            # Der Unique-Index hat zugeschlagen: ein paralleler Aufruf war
            # schneller. Statt zu scheitern, dessen Zeile zurueckgeben - exakt
            # das Verhalten, das offene_gleiche() ohnehin liefern sollte, nur
            # race-sicher (derselbe Fix wie Auftragsbuch.erteilen()).
            with connection() as db:
                row = db.execute(
                    "SELECT id, art, titel, status, runde FROM reviews "
                    "WHERE agent=? AND art=? AND lower(titel)=lower(?) "
                    "AND status IN ('pruefung','revision','offen') "
                    "ORDER BY created_at DESC LIMIT 1",
                    (agent, art, titel[:300])).fetchone()
            if row is None:
                raise
            return {"vorgelegt": True, "id": row["id"], "art": row["art"], "titel": row["titel"][:120],
                    "hinweis": "Lag bereits vor (paralleler Lauf war schneller) - diese Zeile wird verwendet."}
        return {"vorgelegt": True, "id": eintrag_id, "art": art, "titel": titel[:120],
                "hinweis": "Geht zur Prüfung an Jude. Arbeite weiter."}

    def zur_pruefung(self, limit: int = 50) -> list[dict]:
        """Was beim Chef liegt und noch nicht bei Tino ist (älteste zuerst)."""
        limit = max(1, min(int(limit), 200))
        with connection() as db:
            return [dict(row) for row in db.execute(
                "SELECT id,created_at,agent,person,art,titel,quelle,status,anmerkung,runde,score,"
                "substr(inhalt,1,700) AS auszug, length(inhalt) AS laenge "
                "FROM reviews WHERE status='pruefung' "
                "ORDER BY created_at ASC LIMIT ?",
                (limit,))]

    def freigeben(self, review_id: str, anmerkung: str = "", akteur: str = "") -> dict:
        """Jude reicht nach oben durch – ab jetzt sichtbar für Tino."""
        return self._entscheiden(review_id, "offen", anmerkung, akteur)

    def offene_revisionen(self, agent: str) -> list[dict]:
        """Was dieser Mitarbeiter überarbeiten soll — kommt in seinen Prompt.

        ``verlauf`` (die bisherige Beanstandungs-Historie) fehlte hier bis
        07.09.2026 komplett - bei einem Stueck in Runde 11 sah der Mitarbeiter
        beim naechsten Lauf nur die eine Zeile der aktuellen Anmerkung ('zu
        wenig'), nichts von den zehn Runden davor. Ohne die Historie liess
        sich nicht erkennen, ob derselbe Einwand wiederholt uebersehen wird
        oder ob jede Runde etwas anderes bemaengelt."""
        with connection() as db:
            return [dict(row) for row in db.execute(
                "SELECT id,art,titel,anmerkung,runde,verlauf,"
                "substr(inhalt,1,3000) AS inhalt FROM reviews "
                "WHERE agent=? AND status='revision' ORDER BY created_at", (agent,))]

    def offene_gleiche(self, agent: str, art: str, titel: str) -> dict | None:
        """Liegt von diesem Mitarbeiter dieselbe Sache schon in der Schlange?

        Ohne diese Abfrage legte jeder Wiederholungslauf eine neue Zeile an,
        statt an die vorhandene anzuknuepfen: gemessen 04.09.2026 lagen 69 mal
        dieselbe E-Mail 'Kostenlose KI-Potenzialanalyse' und 41 mal dieselbe
        'Infografik 2 fuer KW 36' in der Pruefung, alle in Runde 1. Die
        Wiedervorlage-Automatik griff nicht, weil sie nur ``status='revision'``
        kannte – zum Zeitpunkt des erneuten Einreichens stand die Vorgaengerin
        aber noch auf ``pruefung``.

        ``'offen'`` (bereits von Renate freigegeben, wartet auf Tino) fehlte
        hier bis 11.09.2026 ebenfalls: eine bereits freigegebene, gleichnamige
        Vorlage wurde von einem spaeteren Lauf desselben Mitarbeiters NICHT
        gefunden, weil ihr Status inzwischen 'offen' statt 'pruefung'/
        'revision' war - Folge war eine zweite, komplett eigenstaendige Zeile
        mit identischem Titel, die getrennt durch Renates Pruefung lief und am
        Ende ALS DUPLIKAT NEBEN der ersten in Tinos Abnahme-Warteschlange
        landete (beobachtet bei scraper: zwei 'Trend-Rangliste 11.09.2026'-
        Karten gleichzeitig bei Renate/Tino). 'abgenommen' bleibt bewusst
        aussen vor: ein bereits von Tino abgeschlossenes Stueck soll ein
        spaeterer, echter neuer Tagesbericht NICHT stillschweigend ueberschreiben.

        Der Titel-Abgleich lief bis 14.09.2026 nur ueber SQL ``lower()`` -
        Byte-fuer-Byte-Gleichheit nach Kleinschreibung. Verschiedene
        Bindestrich-Unicodezeichen (gewoehnlicher Bindestrich vs. Non-
        Breaking-Hyphen, siehe _titel_normalisiert() oben) oder ein manuell
        angehaengtes "(Runde N)" liessen den Abgleich fehlschlagen, obwohl
        inhaltlich dieselbe Sache gemeint war - live beobachtet bei derselben
        "GPT-6 Astra"-Postidee als drei getrennten Zeilen ueber drei Tage.
        Der Normalisierungs-Vergleich laeuft darum jetzt in Python statt in
        SQL (Unicode-Uebersetzungstabellen lassen sich in SQLite nicht
        portabel abbilden); die Kandidatenmenge pro Mitarbeiter/Art ist klein
        genug, dass das kein Performance-Thema ist.
        """
        titel = str(titel).strip()[:300]
        if not titel:
            return None
        ziel = _titel_normalisiert(titel)
        with connection() as db:
            kandidaten = db.execute(
                "SELECT id,art,titel,status,runde FROM reviews "
                "WHERE agent=? AND art=? AND status IN ('pruefung','revision','offen') "
                "ORDER BY created_at", (agent, str(art).strip().lower())).fetchall()
        for row in kandidaten:
            if _titel_normalisiert(row["titel"]) == ziel:
                return dict(row)
        return None

    def anzahl_wortgleich(self, agent: str, art: str, ausser_id: str, inhalt: str,
                         status_liste: tuple[str, ...] = ("offen", "abgenommen", "pruefung")) -> int:
        """Wie oft liegt genau dieser Text schon von diesem Mitarbeiter vor,
        ausser der gerade geprueften Zeile selbst? Zieht ``_chefpruefung``s
        Dubletten-Erkennung (services/team.py) aus roher SQL hierher - dieselbe
        Verkapselung, die diese Klasse fuer 'reviews' sonst schon durchgaengig
        hat."""
        platzhalter = ",".join("?" for _ in status_liste)
        with connection() as db:
            return db.execute(
                f"SELECT COUNT(*) FROM reviews WHERE agent=? AND art=? "
                f"AND id!=? AND inhalt=? AND status IN ({platzhalter})",
                (agent, art, ausser_id, inhalt, *status_liste)).fetchone()[0]

    def agenten_mit_offenen_revisionen(self) -> list[dict]:
        """Für den Auftragswächter: wer hat liegengebliebene Revisionen?

        Ohne diesen Aufruf sah ein Mitarbeiter seine Revision erst beim
        nächsten TÄGLICHEN Lauf wieder – eine mittags zurückgewiesene
        Vorlage blieb bis zum nächsten Morgen unbearbeitet liegen, obwohl
        der Auftragswächter stündlich für genau diesen Zweck läuft."""
        with connection() as db:
            return [dict(row) for row in db.execute(
                "SELECT agent, COUNT(*) AS anzahl, MIN(created_at) AS aeltestes FROM reviews "
                "WHERE status='revision' GROUP BY agent ORDER BY aeltestes")]

    # ---------------------------------------------------------------- Tino

    def liste(self, status: str = "offen", limit: int = 50, art: str | None = None) -> list[dict]:
        art = (art or "").strip().lower() or None
        # 'aktiv' = alles, was noch eine Entscheidung braucht (pruefung/offen/
        # revision) - NICHT abgenommen/abgebrochen. Ohne diese eigene Stufe
        # holte 'alle' bei jedem 8s-Refresh saemtliche jemals abgenommenen
        # Vorlagen mit (43 von 55 gemessen 07.09.2026) - reine Ballastfracht,
        # die Tino nie wieder etwas angeht, aber jedes Mal neu gerendert wurde
        # ("cleaner? yeah right...").
        status_filter = "status IN ('pruefung','offen','revision')" if status == "aktiv" else "(?='alle' OR status=?)"
        params = (art, art, max(1, min(int(limit), 200))) if status == "aktiv" else \
            (status, status, art, art, max(1, min(int(limit), 200)))
        with connection() as db:
            # Auszug statt Volltext: bei 50 Vorlagen à 12.000 Zeichen waere die
            # Liste sonst ein halbes Megabyte. Den Rest holt die Oberflaeche
            # ueber ``zeigen`` nach, wenn Tino ihn aufklappt.
            return [dict(row) for row in db.execute(
                "SELECT id,created_at,agent,person,art,titel,quelle,status,anmerkung,runde,score,"
                "entschieden_von,"
                "substr(inhalt,1,700) AS auszug, length(inhalt) AS laenge "
                f"FROM reviews WHERE {status_filter} AND (? IS NULL OR art=?) "
                "ORDER BY created_at DESC LIMIT ?",
                params)]

    def zeigen(self, review_id: str) -> dict:
        with connection() as db:
            row = db.execute("SELECT * FROM reviews WHERE id=?", (review_id,)).fetchone()
        if row is None:
            raise KeyError("Unbekannte Vorlage.")
        return dict(row)

    def abnehmen(self, review_id: str, anmerkung: str = "", akteur: str = "") -> dict:
        result = self._entscheiden(review_id, "abgenommen", anmerkung, akteur)
        try:
            from services.auftraege import Auftragsbuch
            Auftragsbuch().sync_von_review(review_id, "abgenommen")
        except Exception:
            pass
        # austausch/vom-team/ ist ausdruecklich die Warteflaeche VOR der
        # Freigabe (siehe tools/austausch.py, Ordner-Kommentar) - mit einem
        # eigenen 'freigegeben'-Ordner und einer eigenen freigeben()-Funktion
        # dafuer. Live beobachtet: dieser Ordner blieb seit seiner Anlage
        # komplett leer - niemand rief freigeben() je auf, Dateien blieben
        # dauerhaft in vom-team/ liegen, oft mit "final"/"revision_final" im
        # Dateinamen, obwohl der Ordner selbst weiterhin "noch nicht
        # freigegeben" bedeutete (Tino, 15.09.2026: "content is putting
        # documents ito folder they dont allowed to unill approval"). Die
        # Abnahme HIER ist der reale Freigabe-Moment - verschiebt jetzt jede
        # in 'quelle' genannte vom-team-Datei automatisch mit, statt auf
        # einen nie benutzten manuellen Schritt zu warten.
        from tools.austausch import freigeben as _vom_team_freigeben
        for pfad in str(result.get("quelle") or "").split(","):
            pfad = pfad.strip()
            if "austausch/vom-team/" in pfad:
                try:
                    _vom_team_freigeben(pfad.split("austausch/vom-team/", 1)[1])
                except Exception:
                    pass  # eine Datei fehlt/liegt schon woanders - die naechste trotzdem versuchen
        return result

    def revision(self, review_id: str, anmerkung: str, akteur: str = "") -> dict:
        """Zurück an den Mitarbeiter. Die Anmerkung ist Pflicht — ohne sie weiß
        er nicht, was zu ändern ist, und liefert dasselbe noch einmal."""
        if not str(anmerkung).strip():
            raise ValueError("Für eine Revision wird eine Anmerkung benötigt.")
        result = self._entscheiden(review_id, "revision", anmerkung, akteur)
        try:
            from services.auftraege import Auftragsbuch
            Auftragsbuch().sync_von_review(review_id, "revision")
        except Exception:
            pass
        # Ein Vielfaches der Stau-Schwelle (nicht jede einzelne Runde
        # darueber, das waere Alarm-Muedigkeit) - EIN klarer Hinweis an Tino
        # statt eines endlosen, stillen Weiterbouncens. Gilt fuer jede
        # Revisionsquelle gleich (deterministisches Gate, Renates aktive
        # Pruefung, Tinos eigene Ablehnung) - _entscheiden() ist der einzige
        # Ort, an dem jede von ihnen vorbeikommt.
        runde = result.get("runde") or 0
        if runde >= self.STAU_SCHWELLE and runde % self.STAU_SCHWELLE == 0:
            try:
                from services.notifications import NotificationService
                NotificationService().create(
                    "festgefahren",
                    f"Moeglicherweise festgefahren (Runde {runde}): {result['titel'][:70]}",
                    f"'{result['titel']}' von {result.get('person') or result['agent']} wurde "
                    f"bereits {runde}x zurueckgewiesen, ohne durchzukommen. Die Modell-Eskalation "
                    f"greift seit Runde 3 und half hier offenbar nicht mehr weiter - das spricht "
                    f"eher fuer ein strukturelles Problem (Titel-Mismatch zwischen zwei Rollen, "
                    f"ein kaputtes Gate, eine unmoegliche Anforderung) als fuer eine "
                    f"Qualitaetsfrage. Direkt ansehen statt weiter automatisch bouncen zu lassen.")
            except Exception:
                pass
        # Sofort nachfassen statt auf den naechsten Poll-Tick zu warten
        # (11.09.2026 - Tino: eine Revision soll nicht liegen bleiben).
        try:
            from services.scheduler import SchedulerService
            sched = SchedulerService.aktuelle()
            if sched is not None:
                sched.dispatch_now(result["agent"],
                                   "Du hast eine offene Revision - siehe oben im Systemprompt. "
                                   "Arbeite sie ab, bevor du etwas Neues beginnst.")
        except Exception:
            pass
        return result

    def erledigt(self, review_id: str, inhalt: str | None = None,
                 titel: str | None = None, quelle: str | None = None,
                 hook: str | None = None, cta: str | None = None,
                 folien: list[str] | None = None) -> dict:
        """Der Mitarbeiter hat die Revision eingearbeitet.

        Zurück auf ``pruefung``, nicht direkt zu Tino: auch die zweite Fassung
        sieht Jude zuerst. Es entsteht keine neue Zeile – dieselbe wandert eine
        Runde weiter, damit nachvollziehbar bleibt, wie oft etwas zurückkam.

        ``quelle`` fehlte hier bis 06.09.2026 komplett - eine Ueberarbeitung
        konnte ``inhalt``/``titel`` aendern, aber nie die Quelle/Datei, egal
        was der Mitarbeiter tatsaechlich neu erzeugt hatte. Eine zweite oder
        dritte Bildfassung (neuer Dateipfad von generate_image) landete damit
        nie in der Vorlage - sie zeigte weiter auf die erste, oft bereits
        zurueckgewiesene Datei. Das faellt nicht nur optisch auf: die
        automatische Bildpruefung (services/team.py, ``_chefpruefung``) liest
        genau dieses Feld, um zu pruefen, ob ein Bild vorliegt - sie pruefte
        damit staendig die falsche, alte Datei.
        """
        with connection() as db:
            zeile = db.execute("SELECT id, status, runde, anmerkung FROM reviews WHERE id=?",
                              (review_id,)).fetchone()
            if zeile is None:
                raise KeyError("Unbekannte Vorlage.")
            if zeile["status"] == "abgenommen":
                raise ValueError("Diese Vorlage ist bereits abgenommen – lege eine neue Vorlage an.")
            folien_json = (json.dumps([str(f).strip() for f in folien if str(f).strip()])
                          if folien else None)
            db.execute(
                "UPDATE reviews SET "
                "verlauf = CASE WHEN anmerkung != '' "
                "THEN verlauf || '— Runde ' || runde || ': ' || anmerkung || char(10) "
                "ELSE verlauf END, "
                "status='pruefung', runde=runde+1, anmerkung='', "
                "inhalt=COALESCE(?,inhalt), titel=COALESCE(?,titel), "
                "quelle=COALESCE(?,quelle), hook=COALESCE(?,hook), cta=COALESCE(?,cta), "
                "folien=COALESCE(?,folien), entschieden_am=NULL, entschieden_von='' "
                "WHERE id=?",
                (str(inhalt)[:12000] if inhalt else None,
                 str(titel)[:300] if titel else None,
                 str(quelle)[:500] if quelle else None,
                 str(hook)[:300] if hook else None,
                 str(cta)[:200] if cta else None,
                 folien_json, review_id))
        return self.zeigen(review_id)

    def _entscheiden(self, review_id: str, status: str, anmerkung: str, akteur: str = "") -> dict:
        with connection() as db:
            treffer = db.execute("SELECT id FROM reviews WHERE id=?", (review_id,)).fetchone()
            if treffer is None:
                raise KeyError("Unbekannte Vorlage.")
            db.execute("UPDATE reviews SET status=?, anmerkung=?, entschieden_am=?, "
                       "entschieden_von=? WHERE id=?",
                       (status, str(anmerkung)[:2000], datetime.now(timezone.utc).isoformat(),
                        str(akteur).strip(), review_id))
        return self.zeigen(review_id)

    def score_setzen(self, review_id: str, score: int) -> None:
        with connection() as db:
            db.execute("UPDATE reviews SET score=? WHERE id=?",
                       (max(0, min(int(score), 100)), str(review_id).strip()))

    def zusammenfassung(self) -> dict:
        with connection() as db:
            zeilen = db.execute("SELECT status, COUNT(*) c FROM reviews GROUP BY status").fetchall()
        return {row["status"]: row["c"] for row in zeilen}

    def offen_nach_art(self) -> dict:
        """Wie viel je Art auf Tino wartet – speist die Ampeln im Cockpit.

        **Alle** Arten sind enthalten, nicht nur die vier festen. Vorher zählte
        diese Funktion ausschließlich ``COCKPIT_ARTEN``; ein offenes
        ``dokument`` – genau der Fall vom 17.08. – tauchte damit in keiner Ampel
        auf und war im Cockpit unsichtbar. Die vier festen stehen immer da (auch
        mit 0), die übrigen erscheinen, sobald etwas von ihnen offen ist.
        """
        with connection() as db:
            zeilen = db.execute(
                "SELECT art, COUNT(*) c FROM reviews WHERE status='offen' GROUP BY art").fetchall()
        gezaehlt = {row["art"]: row["c"] for row in zeilen}
        return {art: gezaehlt.get(art, 0)
                for art in (*COCKPIT_ARTEN, *sorted(ARTEN - set(COCKPIT_ARTEN)))}
