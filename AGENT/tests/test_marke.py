from __future__ import annotations

from services import marke


def test_onepager_bettet_das_echte_logo_und_die_wortmarke_ein():
    """Bis 13.09.2026 zeichnete _kopf()/_fuss() nur einen Verlauf bzw. Text
    ("Nurovelle") statt das echte Logo aus austausch/.../branding/ zu nutzen -
    jedes erzeugte Dokument zeigte ein erfundenes Text-Logo statt des
    freigegebenen (Tino: "document needs ... header footer logo (btw thats
    everywere missing)"). Seit 15.09.2026: Logo+Wortmarke einmal im Kopf,
    ein zweites kleines Logo im Kopf UND im Fuss (vier Bild-Referenzen
    insgesamt) - die Wortmarke NICHT mehr doppelt im Fuss (siehe
    test_fuss_traegt_keine_wortmarke_mehr unten)."""
    marke._marken_asset_daturi.cache_clear()
    svg, _, _ = marke.onepager("Titel", "Untertitel", [{"kopf": "Kopf", "text": "Text"}])
    assert svg.count("data:image/png;base64,") == 4  # Logo+Wortmarke+2.Logo im Kopf, Logo im Fuss
    assert "<text" not in svg.split("<defs>", 1)[0]  # kein Text-Ersatz vor den Bildern


def test_fuss_traegt_keine_wortmarke_mehr_nur_copyright():
    """Bis 15.09.2026 wiederholte _fuss() die Wortmarke (bereits im Kopf) samt
    Tagline in GROSSBUCHSTABEN - keins von beidem hat im echten Referenz-
    Rahmen (branding/overlay_template.png) einen Fuss-Platz. Live
    zurueckgewiesen (Tino, 15.09.2026: "mixing im header wordmark and logo
    no tagline on footer only wordmark with incorrect tagline no logo")."""
    svg = marke._fuss(1080, 1350)
    assert "Nurovelle_schrift_gold" not in svg  # keine Wortmarken-Datei mehr im Fuss
    assert "BUILDING INTELLIGENT SYSTEMS" not in svg  # keine Grossbuchstaben-Tagline im Fuss
    assert "Nurovelle. Alle Rechte vorbehalten" in svg


def test_kopf_traegt_die_tagline_in_normaler_schreibweise():
    svg = marke._kopf(1080, 1350)
    assert "Building intelligent systems" in svg
    assert "BUILDING INTELLIGENT SYSTEMS" not in svg


def test_onepager_deckelt_eine_stark_ueberdimensionierte_hoehe():
    """Live beobachtet 14.09.2026: ein Aufruf mit hoehe=3508 (A4 bei 300dpi)
    liess bei kurzem Inhalt eine riesige leere Flaeche zwischen dem letzten
    Abschnitt und dem Fuss stehen - die dynamische Hoehe wuchs bisher nur
    nach OBEN nie begrenzt. Ausserdem muss die zurueckgegebene Hoehe (nicht
    die uebergebene) fuers Rastern verwendet werden - sonst bleibt der
    Deckel wirkungslos, weil der Aufrufer weiterhin die rohe Eingabe nutzt."""
    _, _, echte_hoehe = marke.onepager(
        "Titel", "Untertitel", [{"kopf": "Kopf", "text": "Ein kurzer Text."}], hoehe=3508)
    assert echte_hoehe < 1200  # deutlich unter den urspruenglich verlangten 3508


def test_onepager_kuerzt_einen_langen_titel_nicht_mehr_stillschweigend():
    """Bis 15.09.2026 kappte titel_zeilen[:2] die dritte Zeile eines
    laengeren Titels ohne jede Rueckmeldung - live beobachtet: "KI-gestützte
    Chatbots" verschwand komplett aus einem Onepager-Titel."""
    svg, _, _ = marke.onepager(
        "Nurovelle: Effizienz im Kundenservice durch KI-gestützte Chatbots",
        "Untertitel", [{"kopf": "Kopf", "text": "Text"}])
    assert "gestützte Chatbots" in svg
