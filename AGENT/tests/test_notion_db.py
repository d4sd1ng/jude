from __future__ import annotations

import threading
import time
from unittest.mock import Mock, patch

import pytest
from services.notion_db import NotionDatabaseService


def _svc():
    svc = NotionDatabaseService()
    svc.key = "test-key"
    svc._schema_cache["social_posts"] = {
        "name": "social_posts", "titel": "social_posts",
        "felder": {"Titel": "title", "Status": "select",
                   "Geplantes Datum": "date", "Plattform": "multi_select"},
        "erlaubte_werte": {"Status": ["Idee", "Geplant"],
                           "Plattform": ["LinkedIn", "Facebook", "TikTok", "Instagram"]},
    }
    return svc


def _response(json_data, status_ok=True):
    resp = Mock()
    resp.json.return_value = json_data
    resp.raise_for_status.return_value = None
    return resp


@patch("services.notion_db.NotionDatabaseService._database_id", return_value="db-id")
@patch("services.notion_db.requests")
def test_create_rejects_duplicate_title_instead_of_creating_a_second_page(mock_requests, _db_id):
    """Vorher legte notion_create bei jeder Ueberarbeitung (Mitarbeiter ruft im
    Zweifel notion_create statt notion_update auf) einen weiteren Eintrag mit
    demselben Titel an - gemessen 07.09.2026: ein einziger Wochenbeitrag hatte
    am Ende drei Eintraege in social_posts, der eigentlich bearbeitete blieb
    ohne Bild-URL, weil jede Bestaetigung auf eine andere, verwaiste Seite
    zeigte."""
    svc = _svc()
    mock_requests.post.return_value = _response({
        "results": [{"id": "existing-page", "url": "https://notion.so/existing",
                     "properties": {"Titel": {"type": "title",
                                    "title": [{"plain_text": "Wochen-Beitrag KW 36"}]}}}]
    })
    with pytest.raises(ValueError, match="existing-page"):
        svc.create("social_posts", {"Titel": "Wochen-Beitrag KW 36", "Status": "Idee"})
    # Es wurde nur die Suchabfrage abgesetzt, keine Seite angelegt.
    assert mock_requests.post.call_count == 1
    assert "/databases/" in mock_requests.post.call_args[0][0]


@patch("services.notion_db.NotionDatabaseService._database_id", return_value="db-id")
@patch("services.notion_db.requests")
def test_create_duplicate_check_uses_server_side_title_filter(mock_requests, _db_id):
    """Vorher lief der Abgleich ueber query(limit=100) - bei mehr als 100
    Eintraegen in einer Datenbank haette ein Duplikat jenseits der ersten
    Seite niemand gefunden (12.09.2026, Copilot-PR-Review auf PR #10). Jetzt
    ein serverseitiger exakter Filter, unabhaengig von der Datenbankgroesse."""
    svc = _svc()
    mock_requests.post.side_effect = [
        _response({"results": []}),
        _response({"id": "new-page", "url": "https://notion.so/new"}),
    ]
    svc.create("social_posts", {"Titel": "Server-Filter-Test", "Status": "Idee"})
    erste_anfrage = mock_requests.post.call_args_list[0]
    assert erste_anfrage.kwargs["json"] == {
        "filter": {"property": "Titel", "title": {"equals": "Server-Filter-Test"}},
        "page_size": 1,
    }


@patch("services.notion_db.NotionDatabaseService._database_id", return_value="db-id")
@patch("services.notion_db.requests")
def test_create_lock_serializes_concurrent_calls_same_process(mock_requests, _db_id):
    """Pruefung-dann-Anlegen ohne Sperre ist ein reiner Wettlauf: zwei nahezu
    gleichzeitige Aufrufe mit demselben Titel saehen beide 'kein Duplikat' und
    legten beide eine Seite an (12.09.2026, Copilot-PR-Review auf PR #10).
    Ohne die Sperre in create() wuerde dieser Test fehlschlagen - beide
    Threads erfolgreich, kein ValueError."""
    svc = _svc()
    zustand = {"seite_existiert": False}
    ergebnisse: list[str] = []
    ergebnisse_sperre = threading.Lock()

    def fake_post(url, headers=None, json=None, timeout=None):
        if "/query" in url:
            treffer = [{"id": "existing-page"}] if zustand["seite_existiert"] else []
            return _response({"results": treffer})
        # Seiten-Anlage: kuenstliche Verzoegerung oeffnet ein reales
        # Zeitfenster fuer den Wettlauf, wenn die Sperre nicht haelt.
        time.sleep(0.05)
        zustand["seite_existiert"] = True
        return _response({"id": "new-page", "url": "https://notion.so/new"})

    mock_requests.post.side_effect = fake_post

    def _versuch():
        try:
            svc.create("social_posts", {"Titel": "Wettlauf-Test", "Status": "Idee"})
            with ergebnisse_sperre:
                ergebnisse.append("erfolg")
        except ValueError:
            with ergebnisse_sperre:
                ergebnisse.append("abgelehnt")

    threads = [threading.Thread(target=_versuch) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
    assert sorted(ergebnisse) == ["abgelehnt", "erfolg"]


@patch("services.notion_db.NotionDatabaseService._database_id", return_value="db-id")
@patch("services.notion_db.requests")
def test_create_succeeds_when_no_title_collision(mock_requests, _db_id):
    svc = _svc()
    query_response = _response({"results": []})
    create_response = _response({"id": "new-page", "url": "https://notion.so/new"})
    mock_requests.post.side_effect = [query_response, create_response]
    result = svc.create("social_posts", {"Titel": "Ein ganz neuer Beitrag", "Status": "Idee"})
    assert result["angelegt"] is True
    assert result["id"] == "new-page"
    assert mock_requests.post.call_count == 2


def test_validate_korrigiert_unterstrich_und_kleinschreibung_im_feldnamen():
    """Beobachtet 07.09.2026: 'Geplantes_Datum' (Modell-Variante) statt
    'Geplantes Datum' (echter Feldname) schlug bisher hart mit 'Unbekannte
    Felder' fehl - ein reiner Trennzeichen-/Gross-Kleinschreibungs-Fehler,
    kein echtes unbekanntes Feld."""
    svc = _svc()
    fields = {"Titel": "x", "Geplantes_Datum": "2026-09-10"}
    svc._validate("social_posts", fields)
    assert "Geplantes Datum" in fields
    assert "Geplantes_Datum" not in fields


def test_validate_zerlegt_kommagetrennten_multi_select_string():
    """Beobachtet 07.09.2026: 'Plattform': ['LinkedIn, Facebook, TikTok, "
    "Instagram'] (eine einzelne kommagetrennte Zeichenkette in einer Liste "
    "mit nur einem Element) statt vier echter Listeneintraege."""
    svc = _svc()
    fields = {"Titel": "x", "Plattform": ["LinkedIn, Facebook, TikTok, Instagram"]}
    svc._validate("social_posts", fields)
    assert fields["Plattform"] == ["LinkedIn", "Facebook", "TikTok", "Instagram"]


def test_validate_lehnt_wirklich_unbekanntes_feld_weiterhin_ab():
    svc = _svc()
    with pytest.raises(ValueError, match="Unbekannte Felder"):
        svc._validate("social_posts", {"Titel": "x", "Voellig_Erfundenes_Feld": "y"})


def test_update_lehnt_erfundene_page_id_ab_ohne_notion_anzurufen():
    """Live beobachtet 14./15.09.2026: sequencer rief notion_update mit
    page_id='3da08a45-ef00-8148-82f8-e86c2???' auf - buchstaeblich
    Fragezeichen statt der letzten Hex-Stellen. Der Aufruf durchlief trotzdem
    den kompletten Bestaetigungs-Umlauf und scheiterte erst bei Notion selbst
    mit einem kryptischen '400 Bad Request'. Wird jetzt vorher abgefangen,
    mit einer Fehlermeldung, aus der der Mitarbeiter tatsaechlich lernen kann."""
    svc = _svc()
    with patch("services.notion_db.requests") as mock_requests:
        with pytest.raises(ValueError, match="sieht nicht wie eine echte Notion-Seiten-ID aus"):
            svc.update("social_posts", "3da08a45-ef00-8148-82f8-e86c2???", {"Status": "Geplant"})
        mock_requests.patch.assert_not_called()


@patch("services.notion_db.requests")
def test_update_akzeptiert_eine_echte_page_id(mock_requests):
    svc = _svc()
    mock_requests.patch.return_value = _response({})
    page_id = "3da08a45-ef00-8148-82f8-e86c21a2b3c4"
    result = svc.update("social_posts", page_id, {"Status": "Geplant"})
    assert result == {"aktualisiert": True, "id": page_id, "datenbank": "social_posts"}


@patch("services.notion_db.requests")
def test_archive_sends_archived_flag(mock_requests):
    svc = _svc()
    mock_requests.patch.return_value = _response({})
    page_id = "3da08a45ef00814882f8e86c21a2b3c4"
    result = svc.archive("social_posts", page_id)
    assert result == {"archiviert": True, "id": page_id, "datenbank": "social_posts"}
    mock_requests.patch.assert_called_once()
    assert mock_requests.patch.call_args[1]["json"] == {"archived": True}
