"""Generischer Zugriff auf die in ``AGENT/.env`` hinterlegten Notion-Datenbanken.

Die Schlüssel lagen längst vollständig vor (Kontakte, Sequenzen, E-Mail-Inhalte,
Content-Stücke, Scheduling, Rezepte) – es fehlten schlicht die Werkzeuge, um sie
zu benutzen. Statt für jede Datenbank eigenen Code zu schreiben, arbeitet dieser
Dienst schemagetrieben: er liest die Feldliste live aus Notion und wandelt
Werte anhand des dort hinterlegten Typs um. Neue Datenbanken brauchen damit nur
einen Eintrag in ``DATABASES``.
"""

from __future__ import annotations

import os
import re
import threading
from typing import Any

import requests

API = "https://api.notion.com/v1"
VERSION = "2022-06-28"

#: Eine echte Notion-Seiten-ID ist ein UUID (32 Hex-Zeichen, mit oder ohne
#: Bindestriche). update()/archive() interpolierten page_id bis 15.09.2026
#: ungeprueft direkt in die URL - live beobachtet: ein Mitarbeiter (sequencer)
#: rief notion_update mit page_id="3da08a45-ef00-8148-82f8-e86c2???" auf,
#: buchstaeblich mit Fragezeichen statt der letzten Hex-Stellen. Der Aufruf
#: durchlief trotzdem den kompletten Bestaetigungs-Umlauf (Tino musste erst
#: zustimmen) und scheiterte danach ohnehin mit "400 Bad Request" bei
#: Notion - eine Wegwerf-Bestaetigung, keine echte Entscheidung. Wird jetzt
#: VOR der Bestaetigung geprueft, nicht erst beim Ausfuehren.
_PAGE_ID_MUSTER = re.compile(r"^[0-9a-f]{32}$", re.IGNORECASE)


def _page_id_pruefen(page_id: str) -> None:
    ohne_bindestriche = str(page_id).strip().replace("-", "")
    if not _PAGE_ID_MUSTER.match(ohne_bindestriche):
        raise ValueError(
            f"page_id {page_id!r} sieht nicht wie eine echte Notion-Seiten-ID aus (32 "
            f"Hex-Zeichen erwartet). Die echte ID kommt aus notion_query/notion_create, "
            f"nicht aus dem Gedaechtnis oder als Platzhalter erfunden.")

# In-Prozess-Sperre gegen den Race in create() (siehe dort) - MODULEBENE, nicht
# an self haengen: ActionService haelt seine eigene NotionDatabaseService-Instanz
# (services/actions.py), main.py eine weitere fuer die Tool-Registry - eine
# Sperre auf self wuerde diese beiden Instanzen im selben Prozess NICHT
# gegeneinander serialisieren. Schliesst nur den Wettlauf INNERHALB dieses
# Prozesses; zwei getrennte Prozesse/Maschinen gegen dieselbe Notion-Datenbank
# bleiben ungeschuetzt - dafuer gibt es in der Notion-API kein Gegenstueck zu
# einem DB-Unique-Index (12.09.2026, Copilot-PR-Review auf PR #10; siehe
# auftraege.py.erteilen() fuer den Fall, in dem ein echter Unique-Index
# moeglich war).
_ERSTELL_SPERREN: dict[str, threading.Lock] = {}
_SPERREN_WAECHTER = threading.Lock()


def _erstell_sperre(schluessel: str) -> threading.Lock:
    with _SPERREN_WAECHTER:
        return _ERSTELL_SPERREN.setdefault(schluessel, threading.Lock())

#: Kurzname -> Umgebungsvariable. Der Kurzname ist das, was die Agenten angeben.
DATABASES = {
    "kontakte": "NOTION_DB_CONTACTS",
    "sequenzen": "NOTION_DB_SEQUENCES",
    "mail_inhalte": "NOTION_DB_CONTENT",
    "content_stuecke": "NOTION_DB_CONTENT_PIECES",
    "scheduling": "NOTION_DB_SCHEDULING",
    "social_posts": "NOTION_DB_SOCIAL",
    "abonnenten": "NOTION_DB_SUBSCRIBERS",
    "rezepte": "NOTION_DB_RECIPES",
    "essensplan": "NOTION_DB_MEALPLAN",
}


class NotionDatabaseService:
    def __init__(self):
        self.key = os.getenv("NOTION_API_KEY", "").strip().strip('"')
        self._schema_cache: dict[str, dict] = {}

    # ------------------------------------------------------------- Grundlagen

    def available(self) -> bool:
        return bool(self.key)

    def _headers(self) -> dict:
        if not self.key:
            raise RuntimeError("NOTION_API_KEY fehlt in AGENT/.env.")
        return {"Authorization": f"Bearer {self.key}", "Notion-Version": VERSION,
                "Content-Type": "application/json"}

    @staticmethod
    def _database_id(name: str) -> str:
        variable = DATABASES.get(name.strip().lower())
        if variable is None:
            raise ValueError(f"Unbekannte Datenbank {name!r}. Bekannt: {', '.join(sorted(DATABASES))}.")
        value = os.getenv(variable, "").strip().strip('"')
        if not value:
            raise RuntimeError(f"{variable} ist in AGENT/.env nicht gesetzt.")
        return value

    def databases(self) -> list[dict]:
        """Welche Datenbanken eingerichtet sind – ohne Netzzugriff."""
        return [{"name": name, "konfiguriert": bool(os.getenv(variable, "").strip().strip('"'))}
                for name, variable in sorted(DATABASES.items())]

    def schema(self, name: str, refresh: bool = False) -> dict:
        """Feldnamen und -typen. Ohne die schreibt ein Agent ins Leere."""
        if name in self._schema_cache and not refresh:
            return self._schema_cache[name]
        response = requests.get(f"{API}/databases/{self._database_id(name)}",
                                headers=self._headers(), timeout=20)
        response.raise_for_status()
        data = response.json()
        fields, options = {}, {}
        for key, value in data.get("properties", {}).items():
            kind = value.get("type")
            fields[key] = kind
            # Auswahlfelder mit ihren gueltigen Werten ausliefern: schreibt ein
            # Agent einen unbekannten Wert, legt Notion ihn stillschweigend als
            # neue Option an und die Listen verwildern.
            if kind in ("select", "status", "multi_select"):
                spec = value.get(kind) or {}
                choices = [item.get("name") for item in spec.get("options", [])]
                if choices:
                    options[key] = choices
        title = "".join(part.get("plain_text", "") for part in data.get("title", []))
        self._schema_cache[name] = {"name": name, "titel": title, "felder": fields,
                                    "erlaubte_werte": options}
        return self._schema_cache[name]

    # ------------------------------------------------------------ Umwandlung

    @staticmethod
    def _plain(prop: dict) -> Any:
        """Notion-Eigenschaft -> einfacher Python-Wert."""
        kind = prop.get("type")
        value = prop.get(kind)
        if kind in ("title", "rich_text"):
            return "".join(part.get("plain_text", "") for part in value or []).strip()
        if kind == "select":
            return (value or {}).get("name")
        if kind == "multi_select":
            return [item.get("name") for item in value or []]
        if kind == "status":
            return (value or {}).get("name")
        if kind == "date":
            return (value or {}).get("start")
        if kind in ("people", "relation"):
            return [item.get("id") for item in value or []]
        if kind == "formula":
            inner = value or {}
            return inner.get(inner.get("type"))
        return value

    @staticmethod
    def _to_property(kind: str, value: Any) -> dict:
        """Einfacher Wert -> Notion-Eigenschaft, passend zum Feldtyp."""
        if kind == "title":
            return {"title": [{"text": {"content": str(value)[:2000]}}]}
        if kind == "rich_text":
            return {"rich_text": [{"text": {"content": str(value)[:2000]}}]}
        if kind == "number":
            return {"number": float(value)}
        if kind == "checkbox":
            return {"checkbox": bool(value)}
        if kind in ("select", "status"):
            return {kind: {"name": str(value)}}
        if kind == "multi_select":
            items = value if isinstance(value, list) else [value]
            return {"multi_select": [{"name": str(item)} for item in items]}
        if kind == "date":
            return {"date": {"start": str(value)}}
        if kind == "url":
            return {"url": str(value)}
        if kind == "email":
            return {"email": str(value)}
        if kind == "phone_number":
            return {"phone_number": str(value)}
        if kind == "relation":
            items = value if isinstance(value, list) else [value]
            return {"relation": [{"id": str(item)} for item in items]}
        raise ValueError(f"Feldtyp {kind!r} kann nicht geschrieben werden.")

    # ------------------------------------------------------------------ API

    def query(self, name: str, limit: int = 25, search: str | None = None) -> dict:
        """Einträge lesen. ``search`` filtert nachträglich über alle Textfelder,
        weil Notion-Filter je Feldtyp unterschiedlich aufgebaut sein müssten."""
        payload: dict = {"page_size": max(1, min(int(limit), 100))}
        response = requests.post(f"{API}/databases/{self._database_id(name)}/query",
                                 headers=self._headers(), json=payload, timeout=25)
        response.raise_for_status()
        rows = []
        for page in response.json().get("results", []):
            entry = {"id": page.get("id"), "url": page.get("url")}
            for field, prop in page.get("properties", {}).items():
                entry[field] = self._plain(prop)
            rows.append(entry)
        if search:
            needle = search.casefold()
            rows = [row for row in rows
                    if any(needle in str(value).casefold() for value in row.values())]
        return {"datenbank": name, "anzahl": len(rows), "eintraege": rows}

    def _validate(self, name: str, fields: dict) -> dict:
        """Feldnamen und Auswahlwerte prüfen, bevor etwas geschrieben wird.

        Notion legt unbekannte Auswahlwerte stillschweigend als neue Option an –
        nach ein paar Agentenläufen wären die Listen unbrauchbar. Deshalb wird
        hier hart abgewiesen statt stillschweigend erweitert.

        Zwei Normalisierungen VOR der harten Ablehnung (beide wiederholt
        gemessen, zuletzt 07.09.2026, ueber mehrere Mitarbeiter hinweg -
        keine Einzelverwechslung):
        1. Feldnamen mit Leerzeichen ('Geplantes Datum') werden vom Modell
           zuverlaessig als Unterstrich- oder kleingeschriebene Variante
           geschrieben ('Geplantes_Datum'). Statt hart abzulehnen, wird auf
           den echten Feldnamen zurueckgemappt, wenn er nach Entfernen von
           Gross-/Kleinschreibung und Trennzeichen eindeutig passt.
        2. multi_select-Felder (z.B. 'Plattform') bekommen oft eine EINZELNE,
           kommagetrennte Zeichenkette statt einer echten Liste einzelner
           Werte ('LinkedIn, Facebook, TikTok, Instagram' statt vier
           Eintraegen) - wird vor der Optionspruefung aufgeteilt.
        """
        schema = self.schema(name)
        felder, erlaubt = schema["felder"], schema["erlaubte_werte"]

        def _norm(s: str) -> str:
            return s.replace("_", " ").replace("-", " ").casefold().strip()

        lookup = {_norm(f): f for f in felder}
        for key in list(fields):
            if key not in felder:
                echt = lookup.get(_norm(key))
                if echt:
                    fields[echt] = fields.pop(key)

        unknown = [key for key in fields if key not in felder]
        if unknown:
            raise ValueError(f"Unbekannte Felder {unknown}. Vorhanden: {sorted(felder)}.")

        for key in list(fields):
            if felder.get(key) == "multi_select":
                werte = fields[key] if isinstance(fields[key], list) else [fields[key]]
                if len(werte) == 1 and isinstance(werte[0], str) and "," in werte[0]:
                    fields[key] = [teil.strip() for teil in werte[0].split(",") if teil.strip()]

        for key, value in fields.items():
            if key not in erlaubt or value in (None, ""):
                continue
            werte = value if isinstance(value, list) else [value]
            falsch = [str(item) for item in werte if str(item) not in erlaubt[key]]
            if falsch:
                raise ValueError(f"Feld {key!r}: {falsch} ist keine vorhandene Option. "
                                 f"Erlaubt: {erlaubt[key]}.")
        return felder

    def create(self, name: str, fields: dict) -> dict:
        """Legt einen neuen Eintrag an - AUSSER es gibt schon einen nicht
        archivierten Eintrag mit demselben Titel, dann wird abgelehnt statt
        eines Duplikats angelegt.

        Ohne diesen Abgleich legte eine Ueberarbeitung (Mitarbeiter kennt
        seine eigene page_id nicht mehr sicher, ruft im Zweifel notion_create
        statt notion_update auf) bei jeder Runde einen weiteren Eintrag mit
        demselben Titel an. Gemessen 07.09.2026: ein einziger Wochenbeitrag
        hatte am Ende DREI Eintraege in social_posts, zwei davon mit eigener
        Bild-URL, der dritte (der eigentlich bearbeitete) blieb leer - jede
        Bestaetigung fuer seine Bild-URL wartete auf eine Seite, die nie die
        war, an der weitergearbeitet wurde. Titel ist das natuerliche
        Duplikat-Merkmal: es ist das einzige Pflichtfeld jeder Notion-Seite
        (title-Property) und genau das, worueber ein Mitarbeiter seine eigene
        Vorlage wiedererkennt.

        Bewusst KEIN automatisches Update auf den Treffer: notion_create ist
        (anders als notion_update) nicht bestaetigungspflichtig - wuerde
        create() hier selbst update() aufrufen, liesse sich Tinos
        Bestaetigungspflicht fuer Schreibzugriffe auf bestehende Eintraege
        genau darueber umgehen. Der Aufrufer bekommt stattdessen die
        vorhandene page_id genannt und muss bewusst notion_update waehlen -
        das bleibt bestaetigungspflichtig, wie vorgesehen.

        Zwei Korrekturen (12.09.2026, Copilot-PR-Review auf PR #10): Der
        Abgleich lief bisher ueber query(limit=100) - bei mehr als 100
        Eintraegen in einer Datenbank haette ein Duplikat jenseits der ersten
        Seite niemand gefunden. Jetzt ein serverseitiger exakter Titel-Filter
        (siehe unten) statt Client-seitigem Rausfiltern aus einer
        unvollstaendigen Seite - unabhaengig von der Datenbankgroesse in
        einer Anfrage korrekt. Ausserdem war Pruefung-dann-Anlegen ein reiner
        Wettlauf ohne jede Sperre - zwei nahezu gleichzeitige Aufrufe mit
        demselben Titel saehen beide "kein Duplikat" und legten beide an.
        _erstell_sperre() oben schliesst das fuer Aufrufe INNERHALB dieses
        Prozesses (siehe Kommentar dort fuer die Begruendung fuer eine
        Modul- statt Instanz-Sperre); ein echter Unique-Index wie bei
        auftraege.py.erteilen() ist gegen die Notion-API nicht moeglich.
        """
        schema = self._validate(name, fields)
        titel_feld = next((feld for feld, art in schema.items() if art == "title"), None)
        sperre = None
        if titel_feld and fields.get(titel_feld):
            sperre = _erstell_sperre(f"{name}:{str(fields[titel_feld]).strip().casefold()}")
            sperre.acquire()
        try:
            if titel_feld and fields.get(titel_feld):
                titel_wert = str(fields[titel_feld]).strip()
                filter_antwort = requests.post(
                    f"{API}/databases/{self._database_id(name)}/query",
                    headers=self._headers(),
                    json={"filter": {"property": titel_feld, "title": {"equals": titel_wert}},
                          "page_size": 1},
                    timeout=25)
                filter_antwort.raise_for_status()
                treffer_liste = filter_antwort.json().get("results", [])
                if treffer_liste:
                    raise ValueError(
                        f"Es gibt bereits einen Eintrag mit genau diesem Titel (id={treffer_liste[0].get('id')}). "
                        f"Kein neuer Eintrag - nutze stattdessen notion_update mit dieser page_id, "
                        f"um den vorhandenen Eintrag zu aendern.")
            properties = {key: self._to_property(schema[key], value) for key, value in fields.items()}
            response = requests.post(f"{API}/pages", headers=self._headers(),
                                     json={"parent": {"database_id": self._database_id(name)},
                                           "properties": properties}, timeout=25)
            response.raise_for_status()
            page = response.json()
            return {"angelegt": True, "id": page.get("id"), "url": page.get("url"), "datenbank": name}
        finally:
            if sperre is not None:
                sperre.release()

    def update(self, name: str, page_id: str, fields: dict) -> dict:
        _page_id_pruefen(page_id)
        schema = self._validate(name, fields)
        properties = {key: self._to_property(schema[key], value) for key, value in fields.items()}
        response = requests.patch(f"{API}/pages/{page_id}", headers=self._headers(),
                                  json={"properties": properties}, timeout=25)
        response.raise_for_status()
        return {"aktualisiert": True, "id": page_id, "datenbank": name}

    def archive(self, name: str, page_id: str) -> dict:
        """Eine Seite in den Papierkorb legen - fuer Duplikate, die nach dem
        Zusammenfuehren (siehe create() oben) uebrig bleiben. Notion loescht
        dabei nichts endgueltig; archivierte Seiten liegen im Papierkorb und
        sind von dort wiederherstellbar."""
        _page_id_pruefen(page_id)
        response = requests.patch(f"{API}/pages/{page_id}", headers=self._headers(),
                                  json={"archived": True}, timeout=25)
        response.raise_for_status()
        return {"archiviert": True, "id": page_id, "datenbank": name}
