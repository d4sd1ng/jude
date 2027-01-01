"""Die Markenwerte von Nurovelle an einer Stelle – und Vorlagen, die sie einhalten.

Ausgelesen aus der Live-Seite nurovelle.de am 14.08.2026; dort standen sie als
CSS-Variablen, waren aber nirgends im System hinterlegt. Entsprechend beliebig
sah alles aus, was das Team erzeugte.

Warum Vorlagen statt Bildmodell: Onepager und Infografiken bestehen fast nur aus
Schrift, und Bildmodelle verhunzen Schrift zuverlässig. Als SVG gesetzt stimmen
Typografie, Farben und Abstände exakt, und eine Zahl lässt sich später ändern,
ohne das Bild neu zu erzeugen.
"""

from __future__ import annotations

import base64
import mimetypes
from functools import lru_cache
from html import escape

#: Farbwerte der Marke.
# Exakte Werte aus project_files/nurovelle-tokens.css (kanonische Quelle,
# gespiegelt aus styleguide.md) – die vorherigen Werte hier waren am
# 14.08. von der Live-Seite abgelesen und wichen an mehreren Stellen ab.
SCHWARZ = "#050706"
SCHWARZ_MATT = "#080b09"
GRUEN_TIEF = "#0a1913"
GRUEN_SMARAGD = "#112b21"
GRUEN_FOREST = "#163a26"  # entspricht --color-emerald-bright
GRUEN_AKZENT = "#163a26"  # kein eigener heller Akzentgruen-Ton im Styleguide – bislang erfunden, hier auf Emerald Bright vereinheitlicht
GUNMETAL = "#252b2c"
GUNMETAL_DUNKEL = "#15191a"
GOLD_KANTE = "#a55d07"
GOLD_GLANZ = "#fae385"
GOLD_MITTE = "#b47e11"
# Bestätigt von Tino (03.09.): so ist es live auf der Homepage umgesetzt,
# unabhängig davon, wie die Semantic-Mapping-Kommentare in nurovelle-tokens.css
# es beschreiben – Rahmen bekommen den 2-Farben-Verlauf, das goldene Wort in
# Überschriften den 4-Farben-Verlauf.
GOLD_RAHMEN_VERLAUF = ("#dfbd69", "#926f34")           # Rahmen/Karten-Frames (2 Farben)
GOLD_WORT_VERLAUF = ("#ae8625", "#f7ef8a", "#d2ac47", "#edc967")  # das eine goldene Wort (4 Farben)
GOLD_DOKUMENT_VERLAUF = ("#c5a059", "#fdf0cd", "#d4af37")  # Rückfall für Medien ohne CSS-Verlauf (E-Mail-Volltext)
HELL = "#f5f7f4"
HELL_GEDECKT = "#b9c3bd"

#: Schriften. Exo 2 für Überschriften, Inter für Fließtext – wie auf der Seite.
SCHRIFT_TITEL = "'Exo 2', 'Trebuchet MS', sans-serif"
SCHRIFT_TEXT = "Inter, 'DejaVu Sans', sans-serif"

CLAIM = "Building intelligent systems"

# Eigene Konstante (13.09.2026, vorher nur als Prosa in BRAND_BRIEF unten
# vergraben) - team_gate.py braucht den exakten Wortlaut fuer einen echten
# Abgleich, keinen aus dem Fliesstext neu herausgelesenen.
HAUPT_CTA = "Kostenlose KI-Potenzialanalyse"

# An JEDEN generate_image-Aufruf angehaengt, nicht nur dem Mitarbeiter als
# Anweisung mitgegeben: ein Prompt ohne diese Zeilen erzeugte zuverlaessig
# beliebige Bilder, weil die Marke nur in der Rolle stand, nicht im
# tatsaechlichen API-Aufruf (gemessen 03.09.2026, "branding isnt really
# considered on generating anything"). Aus styleguide.md Abschnitt 17.
BILD_STIL_SUFFIX = (
    # Frueher standen Schwarz/Smaragdgruen mit Hex-Wert nebeneinander und
    # "Gunmetal-Flaechen" ganz ohne eigenen Hex-Wert, ohne Mengen-/Rangangabe.
    # Ergebnis (wiederholt beobachtet, u.a. Angebotsuebergabe-Post und
    # Infografik 2, je ueber 5 Revisionsrunden): Bilder wurden ueberwiegend
    # gruen statt Gunmetal-dominiert, weil Smaragdgruen der einzige Farbwert
    # mit praeziser Zahl war und das Modell sich daran verankerte. Fix: jede
    # Flaeche bekommt einen Hex-Wert UND einen expliziten Rang/Mengenanteil,
    # aus styleguide.md Abschnitt 6/9 ("Gunmetal als technische Flaeche",
    # "dunkles Gunmetal / Smaragd / Gold-Highlights" - Gunmetal zuerst).
    f" Bildstil, in dieser Rangfolge nach Flaechenanteil: (1) Gunmetal "
    f"({GUNMETAL}, dunkler Uebergang zu {GUNMETAL_DUNKEL}) ist die dominante "
    "Flaeche und das Hauptmaterial - metallisch, technisch, nimmt den groessten "
    f"Teil des Bildes ein. (2) mattes Schwarz ({SCHWARZ}) als Tiefe/Grund "
    f"dahinter. (3) dunkles Smaragdgruen ({GRUEN_SMARAGD}) NUR als Schatten, "
    "Unterton oder schwacher Reflex innerhalb der Gunmetal-Flaechen - niemals "
    "eine eigene grosse Flaeche, niemals die Hauptfarbe, niemals mehr Flaeche "
    f"als Gunmetal. (4) Gold ({GOLD_MITTE}) ganz zuletzt und nur sparsam als "
    "einzelner Akzent (Kante, Lichtsaum oder Detail) - kein zweiter Akzent, "
    "kein Farbverlauf quer durchs Bild. Raeumliche Form, technische "
    "Glas-/Metallwirkung, ruhiges gerichtetes Licht - wirkt wie eine teure "
    "Manufaktur, nicht wie eine Werbeanzeige. Kein Text, keine Labels, keine "
    "Logos im Bild, sofern nicht ausdruecklich verlangt. Ausgeschlossen: "
    "grossflaechiges oder dominantes Gruen, Cyan, Blau als Hauptfarbe, Violett, "
    "Neon, Regenbogenverlaeufe, generische KI-Roboter, Stockfoto-Buerowelt, "
    "Sci-Fi-Konsolen, Gaming- oder Casino-Anmutung."
)

BRAND_BRIEF = f"""NUROVELLE-BRAND-REGELN – VERBINDLICH FÜR JEDES KUNDEN-/ÖFFENTLICHKEITSGERICHTETE ERZEUGNIS
Gilt für: Landingpages, Social-Posts, Banner, Newsletter, Dokumente/Grafiken, die Tino oder ein Kunde zu sehen bekommt.
Gilt NICHT für: interne Status-/Tagesreports an Tino (z.B. "heute nichts zu tun", Lead-Zahlen, Fehlermeldungen). Ein
interner Report bekommt KEINE Tagline, KEINEN CTA, KEIN Gold-Wort und KEINE Marken-Textbausteine – er berichtet nur,
was passiert ist. Diese Regeln auf einen internen Report zu pressen (gemessen 03.09.2026 bei outreach: ein "heute
nichts zu tun"-Report bekam Tagline und CTA angehängt) ist selbst ein Fehler, kein Pflichtprogramm.
Marke: Nurovelle.
Wortmarke: Nurovelle.
Tagline: {CLAIM}.
Kurz-Claim: Klarheit. Prozesse. Zukunft.
Schriften: {SCHRIFT_TITEL} für Überschriften und {SCHRIFT_TEXT} für Fließtext.
Farben: matter schwarzer/graphitfarbener Grund ({SCHWARZ}, {SCHWARZ_MATT}), tiefes Grün ({GRUEN_TIEF}, {GRUEN_SMARAGD}, {GRUEN_FOREST}), Emerald-Akzent ({GRUEN_AKZENT}) und Gold nur sparsam ({GOLD_KANTE}, {GOLD_MITTE}, {GOLD_GLANZ}).
Verläufe: den vorhandenen Goldverlauf für Wortmarke, feine Linien und einzelne Hervorhebungen; den vorhandenen Grundverlauf von tiefem Grün zu mattem Schwarz für Flächen. Keine neuen Verläufe erfinden.
Karten: matte dunkle Flächen, klare Kanten, ruhige hochwertige Abstände. Jede Karte ist entweder eine Gold-Karte oder eine Grün(Smaragd)-Karte – fester Kontrast, nie beliebig kombiniert: eine Gold-Karte bekommt IMMER einen Smaragd-Rahmen, eine Grün-Karte bekommt IMMER einen Gold-Verlaufsrahmen. Diese Zuordnung ist systemweit fix, nicht pro Erzeugnis neu entscheiden.
Goldwort-Regel (aus dem Styleguide, medienabhängig!): Auf der Website trägt die ganze Überschrift den Goldverlauf. Überall sonst (Dokumente, Angebote, Social-Beiträge, Newsletter) trägt GENAU EIN Wort pro Überschrift/Unterzeile den Goldverlauf – das inhaltlich tragende, nie zwei, nie die ganze Zeile; findet sich kein tragendes Wort, wird die Überschrift gekürzt statt ein beliebiges Wort einzufärben. Das Wort "Nurovelle" wird IMMER in Gold gesetzt, unabhängig vom Medium.
Drei Gold-Verläufe, nicht austauschbar (so live auf der Homepage umgesetzt): Rahmen/Karten-Frames bekommen den 2-Farben-Verlauf ({GOLD_RAHMEN_VERLAUF[0]} → {GOLD_RAHMEN_VERLAUF[1]}). Das eine goldene Wort in Überschriften bekommt den 4-Farben-Verlauf ({', '.join(GOLD_WORT_VERLAUF)}). Nur wenn kein CSS-Verlauf möglich ist (z. B. reiner E-Mail-Text ohne background-clip-Unterstützung): Vollton {GOLD_MITTE} oder ersatzweise der 3-Farben-Dokumentverlauf ({', '.join(GOLD_DOKUMENT_VERLAUF)}).
Verbindliche Quelle: project_files/styleguide.md (mit read_project_file lesen) – bei Widerspruch zu diesem Kurzbrief gilt der Styleguide.
Bevorzugter Vorlagenordner: austausch/an-team/vorlagen/nurovelle/.
Logo: austausch/an-team/vorlagen/nurovelle/nurovelle_logo_gold.png.
Wortmarke: austausch/an-team/vorlagen/nurovelle/Nurovelle_schrift_gold.png.
Freigegebene Referenzen: launchpost.png, Potentialanalyse_post.png, karussell_5_wege.zip und Karrussell_7_Prozesse,.zip in diesem Ordner. ZIP-Dateien vor Verwendung vollständig prüfen und nicht als einzelne ungeprüfte Bilder interpretieren.
Weitere Logos, Icons und Karten: ausschließlich freigegebene Dateien aus diesem Vorlagenordner und data/marke/assets/ verwenden. Keine Ersatzlogos, generischen KI-Symbole oder erfundenen Icons.
CTA: Haupt-CTA ist ausschließlich "{HAUPT_CTA}" mit Link nurovelle.de/analyse.html – wortgleich verwenden, nicht umformulieren. Sekundär-CTAs (z. B. KI-Quick-Start) nur wortgleich aus austausch/an-team/09_monetarisierung.md übernehmen, sonst weglassen. Keine neuen Angebote, Rabatte, Buttons oder CTA-Texte erfinden.
CTA-Umsetzung ist NICHT frei gestaltbar: die Pfeil-Wechsel/Gold-Fill-Interaktion aus austausch/an-team/vorlagen/nurovelle/cta-vorlage.html ist wortgleich das komplette Markup und CSS, das jeder Nurovelle-CTA verwendet. Bei einem HTML/CSS-Erzeugnis mit CTA IMMER zuerst diese Datei mit read_project_file lesen und Markup+CSS 1:1 übernehmen (nur href/Text anpassen) – ein aus der Beschreibung nachgebauter CTA sieht zuverlässig anders aus als das Original.
Dokumente und Grafiken: Wortmarke Nurovelle, die Tagline und die freigegebene CTA sichtbar nach freigegebener Vorlage einsetzen; Farben, Verläufe, Karten, Icons und CTA vor der Abgabe prüfen.
PREMIUM-MASSSTAB, bisher regelmäßig verfehlt: reiner Fließtext ohne Bilder, Icons, Karten oder Formen ist NICHT premium und wird nicht abgenommen. Jedes Dokument/jede Grafik/Landingpage braucht sichtbare visuelle Elemente – Bilder aus dem Vorlagenordner, Icons, Karten mit Rahmen, das Cube-/Glas-Bildstil aus §17 des Styleguides. Ein Text mit Überschrift und Absätzen, aber ohne echte Grafik-/Bildkomponente, gilt als unfertig, unabhängig davon, wie gut der Text selbst ist.
Nie verwenden: Blau als Markenfarbe, alte Marken wie Autonova oder Politara, beliebige Stock-/Roboteroptik oder nicht belegte Logos."""

#: Gemeinsame Grundlage: Verlauf, Goldkante, Schriftimport.
_DEFS = f"""
  <defs>
    <linearGradient id="gold" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="{GOLD_RAHMEN_VERLAUF[0]}"/>
      <stop offset="100%" stop-color="{GOLD_RAHMEN_VERLAUF[1]}"/>
    </linearGradient>
    <linearGradient id="goldwort" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="{GOLD_WORT_VERLAUF[0]}"/><stop offset="35%" stop-color="{GOLD_WORT_VERLAUF[1]}"/>
      <stop offset="65%" stop-color="{GOLD_WORT_VERLAUF[2]}"/><stop offset="100%" stop-color="{GOLD_WORT_VERLAUF[3]}"/>
    </linearGradient>
    <linearGradient id="grund" x1="0" y1="0" x2="0.6" y2="1">
      <stop offset="0%" stop-color="{GRUEN_TIEF}"/><stop offset="60%" stop-color="{SCHWARZ}"/>
      <stop offset="100%" stop-color="{SCHWARZ_MATT}"/>
    </linearGradient>
  </defs>
"""


@lru_cache(maxsize=None)
def _marken_asset_daturi(dateiname: str) -> str | None:
    """Eine Datei aus dem echten Marken-Vorlagenordner (austausch/an-team/
    vorlagen/nurovelle/branding/) als data:-URI - dieselbe Notwendigkeit wie
    bei _icon_daturi() weiter unten: Chromium rasterisiert das SVG isoliert
    (services/rasterizer.py), ein relativer Dateipfad waere dort nicht
    aufloesbar. Gecacht, weil onepager()/infografik() dieselben zwei Dateien
    (Logo, Wortmarke) bei jedem Aufruf neu laden wuerden.

    Fehlt die Datei: None, still - ein fehlendes Markenbild soll die Grafik
    nicht zum Absturz bringen, nur auf den bisherigen Text-Ersatz zurueckfallen
    (wie bei _icon_daturi()).
    """
    from core.paths import JUDE_DIR
    ziel = JUDE_DIR / "austausch" / "an-team" / "vorlagen" / "nurovelle" / "branding" / dateiname
    if not ziel.is_file():
        return None
    typ = mimetypes.guess_type(ziel.name)[0] or "image/png"
    daten = base64.b64encode(ziel.read_bytes()).decode("ascii")
    return f"data:{typ};base64,{daten}"


def _kopf(breite: int, hoehe: int) -> str:
    """Hintergrund, Goldlinie, Logo+Wortmarke UND (15.09.2026 korrigiert) die
    Tagline oben - vorher stand die Tagline faelschlich im Fuss, uppercase,
    als haette sie dort ihren Platz. Der echte Referenz-Rahmen
    (austausch/.../branding/overlay_template.png, direkt gegengeprueft
    15.09.2026) zeigt sie eindeutig im KOPF, direkt unter der Wortmarke, in
    normaler Gross-/Kleinschreibung ("Building intelligent systems", nicht
    GROSSBUCHSTABEN) - der Fuss traegt dort stattdessen nur die
    Copyright-Zeile (siehe _fuss() unten). Ein kleines zweites Logo oben
    rechts gehoert laut derselben Referenz ebenfalls zum Kopf."""
    teile = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{breite}" height="{hoehe}" '
             f'viewBox="0 0 {breite} {hoehe}" font-family="{SCHRIFT_TEXT}">{_DEFS}'
             f'<rect width="{breite}" height="{hoehe}" fill="url(#grund)"/>'
             f'<rect x="0" y="0" width="{breite}" height="3" fill="url(#gold)"/>']
    logo = _marken_asset_daturi("nurovelle_logo_gold.png")
    wortmarke = _marken_asset_daturi("Nurovelle_schrift_gold.png")
    if logo:
        teile.append(f'<image href="{logo}" x="56" y="24" width="40" height="40"/>')
        # Zweites, kleines Logo oben rechts - wie im Referenz-Rahmen.
        teile.append(f'<image href="{logo}" x="{breite-76}" y="20" width="28" height="28"/>')
    if wortmarke:
        # Seitenverhaeltnis der echten Datei (1098x250 ≈ 4,39:1) - eine feste
        # Breite/Hoehe ohne dieses Verhaeltnis verzerrt den Schriftzug.
        teile.append(f'<image href="{wortmarke}" x="104" y="30" width="132" height="30.1"/>')
    teile.append(f'<text x="104" y="76" fill="{HELL_GEDECKT}" font-size="12" '
                 f'letter-spacing="1.5">{escape(CLAIM)}</text>')
    return "".join(teile)


def _fuss(breite: int, hoehe: int) -> str:
    """Copyright-Zeile und ein kleines zweites Logo unten rechts - auf jedem
    Erzeugnis gleich.

    Bis 15.09.2026 wiederholte diese Funktion die Wortmarke (bereits im Kopf)
    zusammen mit der Tagline in GROSSBUCHSTABEN - keins von beidem hat im
    echten Referenz-Rahmen (overlay_template.png) einen Fuss-Platz: dort
    steht die Wortmarke nur einmal oben, die Tagline direkt darunter in
    normaler Schreibweise, und der Fuss traegt ausschliesslich die
    Copyright-Zeile plus ein kleines zweites Logo - live als Doppelung und
    falsche Schreibweise zurueckgewiesen (Tino, 15.09.2026: "mixing im header
    wordmark and logo no tagline on footer only wordmark with incorrect
    tagline no logo")."""
    from datetime import datetime, timezone
    logo = _marken_asset_daturi("nurovelle_logo_gold.png")
    jahr = datetime.now(timezone.utc).year
    teile = [f'<text x="{breite/2}" y="{hoehe-30}" fill="{HELL_GEDECKT}" font-size="12" '
             f'text-anchor="middle">© {jahr} Nurovelle. Alle Rechte vorbehalten.</text>']
    if logo:
        teile.append(f'<image href="{logo}" x="{breite-76}" y="{hoehe-56}" width="28" height="28"/>')
    teile.append('</svg>')
    return "".join(teile)


def _umbruch(text: str, zeichen: int) -> list[str]:
    zeilen, zeile = [], ""
    for wort in str(text).split():
        if len(zeile) + len(wort) + 1 > zeichen and zeile:
            zeilen.append(zeile)
            zeile = wort
        else:
            zeile = f"{zeile} {wort}".strip()
    if zeile:
        zeilen.append(zeile)
    return zeilen


def _icon_daturi(pfad: str) -> str | None:
    """Ein Icon aus dem Homepage-Repo (assets.md Abschnitt 4) als data:-URI,
    damit es direkt im SVG steht statt als externer Verweis - Chromium
    rasterisiert das SVG spaeter isoliert (services/rasterizer.py), ein
    relativer Dateipfad waere dort nicht aufloesbar.

    Fehlt die Datei oder ist kein Pfad angegeben: ``None``, still - ein
    fehlendes Icon soll die ganze Grafik nicht zum Absturz bringen, die
    Karte faellt dann auf den reinen Text-/Balken-Aufbau zurueck.
    """
    if not pfad:
        return None
    from tools.datei_lesen import _homepage_repo_wurzel
    wurzel = _homepage_repo_wurzel()
    if wurzel is None:
        return None
    ziel = (wurzel / str(pfad).strip().lstrip("/")).resolve()
    if wurzel not in ziel.parents or not ziel.is_file():
        return None
    typ = mimetypes.guess_type(ziel.name)[0] or "image/png"
    daten = base64.b64encode(ziel.read_bytes()).decode("ascii")
    return f"data:{typ};base64,{daten}"


def infografik(kicker: str, titel: str, kennzahlen: list[dict],
               fussnote: str = "", breite: int = 1080, hoehe: int = 1350) -> tuple[str, int, int]:
    """Eine Infografik mit bis zu vier Kennzahlen.

    Gibt ``(svg, breite, hoehe)`` zurueck - ``hoehe`` kann von der uebergebenen
    abweichen (waechst mit dem Inhalt), der Aufrufer muss zum Rastern die
    HIER zurueckgegebenen Werte nutzen, nicht die urspruenglich uebergebenen.

    ``kennzahlen``: ``[{"wert": "8 h", "label": "Dokumentation pro Woche",
    "icon": "assets/icons/icons_vorteile/icon3.png"}, …]`` – ``icon`` ist
    optional, ein Pfad relativ zum Homepage-Repo (siehe assets.md Abschnitt 4).
    Die Werte stehen in Gold, die Erläuterung darunter gedeckt – Gold bleibt der
    einzige Akzent, sonst kippt der Auftritt ins Werbliche.
    """
    titel_zeilen = _umbruch(titel, 26)[:3]
    eintraege = kennzahlen[:4]
    # Die Fusszeile steht auf einer festen Position relativ zu 'hoehe', die
    # Kennzahlen-Kacheln wachsen von oben mit fester Kachelhoehe (148px) je
    # Eintrag - eine zu klein gewaehlte 'hoehe' liess die letzte Kachel bislang
    # direkt in die Fusszeile hineinlaufen (gemessen 10.09.2026: Aufruf mit
    # hoehe=800 bei vier Kennzahlen ueberlappte "Nurovelle" mit der letzten
    # Kachel - fuer den Aufrufer unsichtbar, sichtbar erst im fertigen PNG).
    # Die Canvas waechst deshalb automatisch mit, statt eine zu kleine Vorgabe
    # unveraendert und ungeprueft zu uebernehmen.
    y_ende = 210 + len(titel_zeilen) * 74 + 40 + len(eintraege) * 148
    hoehe = max(int(hoehe), y_ende + 190)
    teile = [_kopf(breite, hoehe)]
    teile.append(f'<text x="56" y="130" fill="url(#goldwort)" font-size="20" '
                 f'font-weight="600" letter-spacing="3.4">{escape(kicker.upper())}</text>')
    y = 210
    for zeile in titel_zeilen:
        teile.append(f'<text x="56" y="{y}" fill="{HELL}" font-family="{SCHRIFT_TITEL}" '
                     f'font-size="62" font-weight="700">{escape(zeile)}</text>')
        y += 74
    y += 40
    for eintrag in eintraege:
        icon_uri = _icon_daturi(eintrag.get("icon", ""))
        text_x = 86
        if icon_uri:
            teile.append(f'<image href="{icon_uri}" x="56" y="{y-4}" width="52" height="52"/>')
            text_x = 124
        else:
            teile.append(f'<rect x="56" y="{y-4}" width="4" height="86" fill="url(#gold)"/>')
        teile.append(f'<text x="{text_x}" y="{y+48}" fill="url(#goldwort)" '
                     f'font-family="{SCHRIFT_TITEL}" font-size="58" font-weight="800">'
                     f'{escape(str(eintrag.get("wert","")))}</text>')
        for i, zeile in enumerate(_umbruch(eintrag.get("label", ""), 44)[:2]):
            teile.append(f'<text x="{text_x}" y="{y+78+i*24}" fill="{HELL_GEDECKT}" '
                         f'font-size="21">{escape(zeile)}</text>')
        y += 148
    if fussnote:
        for i, zeile in enumerate(_umbruch(fussnote, 62)[:2]):
            teile.append(f'<text x="56" y="{hoehe-120+i*24}" fill="{HELL_GEDECKT}" '
                         f'font-size="18">{escape(zeile)}</text>')
    teile.append(_fuss(breite, hoehe))
    # Gibt die TATSAECHLICH verwendete (gewachsene) Hoehe mit zurueck - der
    # Aufrufer (tools/bilder.py) rasterisierte bis 15.09.2026 immer mit der
    # ROH uebergebenen 'hoehe', nicht mit dieser intern gewachsenen. Bei
    # jedem Inhalt, der mehr Platz brauchte als angegeben, zeigte das
    # fertige PNG darum abgeschnittenen statt vollstaendigen Inhalt.
    return "".join(teile), breite, hoehe


def onepager(titel: str, untertitel: str, abschnitte: list[dict],
             abschluss: str = "", breite: int = 1240, hoehe: int = 1754) -> tuple[str, int, int]:
    """Ein Onepager in A4-Verhältnis.

    Gibt ``(svg, breite, hoehe)`` zurueck - ``hoehe`` kann von der
    uebergebenen abweichen (waechst mit dem Inhalt, wird aber auch nach oben
    gedeckelt, siehe unten), der Aufrufer muss zum Rastern die HIER
    zurueckgegebenen Werte nutzen, nicht die urspruenglich uebergebenen.

    ``abschnitte``: ``[{"kopf":…, "text":…, "icon": "assets/icons/icons_service/icon2.png"}]``
    – ``icon`` ist optional, ein Pfad relativ zum Homepage-Repo (siehe
    assets.md Abschnitt 4).

    Jeder Abschnitt ist (15.09.2026) eine ECHTE Karte - gefuellte,
    umrandete Flaeche, abwechselnd Gruen-Karte (Smaragd-Fuellung, Gold-
    Verlaufsrahmen) und Gold-Karte (Gold-Fuellung, Smaragd-Rahmen), exakt der
    feste Kontrast aus BRAND_BRIEF ("eine Gold-Karte bekommt IMMER einen
    Smaragd-Rahmen, eine Gruen-Karte bekommt IMMER einen Gold-Verlaufsrahmen").
    Bis dahin gab es hier nur nackten Text mit optionalem Icon, keine
    Flaeche, kein Rahmen - genau das PREMIUM-MASSSTAB-Verbot aus demselben
    Brief ("reiner Fliesstext ohne Bilder, Icons, Karten oder Formen ist
    NICHT premium und wird nicht abgenommen"), live bestaetigt durch
    designers eigene Vorlage (Tino, 15.09.2026: "why is designer giving a
    fucking text layout").
    """
    titel_zeilen = _umbruch(titel, 30)[:4]
    untertitel_zeilen = _umbruch(untertitel, 62)[:3]
    eintraege = abschnitte[:5]
    # Jede Karte braucht Innenabstand (24px oben/unten) zusaetzlich zur
    # reinen Textzeilenhoehe - vorher war die Hoehen-Vorausberechnung nur auf
    # nackten Text ausgelegt.
    KARTEN_PAD = 24
    def _kartenhoehe(abschnitt: dict) -> int:
        return KARTEN_PAD + 40 + len(_umbruch(abschnitt.get("text", ""), 68)[:5]) * 30 + KARTEN_PAD
    # Dieselbe Ursache wie in infografik() oben: die Abschluss-Box haengt an
    # einer festen Position relativ zu 'hoehe', der Inhalt waechst von oben -
    # bei zu klein gewaehlter 'hoehe' lief der letzte Abschnitt in die Box
    # bzw. die Fusszeile hinein. Canvas waechst deshalb mit dem tatsaechlichen
    # Inhalt mit, statt eine zu kleine Vorgabe unveraendert zu uebernehmen.
    #
    # Nach oben aber bewusst GEDECKELT, nicht nur nach unten offen: eine zu
    # GROSS gewaehlte 'hoehe' (Aufrufer nannte 3508px A4-bei-300dpi, obwohl
    # der Inhalt nur ~900px brauchte, 14.09.2026) liess bislang eine riesige
    # leere Flaeche zwischen Inhalt und Fuss stehen. min() begrenzt das
    # Wachstum auf hoechstens 20% mehr als tatsaechlich noetig.
    y_ende = 210 + len(titel_zeilen) * 68 + len(untertitel_zeilen) * 34 + 60 + 40
    for abschnitt in eintraege:
        y_ende += _kartenhoehe(abschnitt) + 20
    mindesthoehe = y_ende + (230 if abschluss else 170)
    hoehe = min(max(int(hoehe), mindesthoehe), round(mindesthoehe * 1.2))
    teile = [_kopf(breite, hoehe)]
    y = 210
    for zeile in titel_zeilen:
        teile.append(f'<text x="72" y="{y}" fill="{HELL}" font-family="{SCHRIFT_TITEL}" '
                     f'font-size="56" font-weight="700">{escape(zeile)}</text>')
        y += 68
    for zeile in untertitel_zeilen:
        teile.append(f'<text x="72" y="{y+14}" fill="{HELL_GEDECKT}" font-size="24">'
                     f'{escape(zeile)}</text>')
        y += 34
    y += 60
    teile.append(f'<rect x="72" y="{y}" width="{breite-144}" height="2" fill="url(#gold)"/>')
    y += 40
    for i, abschnitt in enumerate(eintraege):
        karten_h = _kartenhoehe(abschnitt)
        gold_karte = i % 2 == 1
        fuellung = f'{GOLD_MITTE}' if gold_karte else GRUEN_SMARAGD
        fuellung_deckkraft = '0.16' if gold_karte else '1'
        rahmen = GRUEN_SMARAGD if gold_karte else 'url(#gold)'
        teile.append(f'<rect x="72" y="{y}" width="{breite-144}" height="{karten_h}" '
                     f'fill="{fuellung}" fill-opacity="{fuellung_deckkraft}" '
                     f'stroke="{rahmen}" stroke-width="1.5" rx="8"/>')
        text_y = y + KARTEN_PAD + 28
        icon_uri = _icon_daturi(abschnitt.get("icon", ""))
        kopf_x = 96
        if icon_uri:
            teile.append(f'<image href="{icon_uri}" x="96" y="{text_y-32}" width="40" height="40"/>')
            kopf_x = 148
        teile.append(f'<text x="{kopf_x}" y="{text_y}" fill="url(#goldwort)" font-family="{SCHRIFT_TITEL}" '
                     f'font-size="30" font-weight="700">{escape(abschnitt.get("kopf",""))}</text>')
        text_y += 40
        for zeile in _umbruch(abschnitt.get("text", ""), 68)[:5]:
            teile.append(f'<text x="96" y="{text_y}" fill="{HELL}" font-size="21">'
                         f'{escape(zeile)}</text>')
            text_y += 30
        y += karten_h + 20
    if abschluss:
        teile.append(f'<rect x="72" y="{hoehe-210}" width="{breite-144}" height="86" '
                     f'fill="{GRUEN_SMARAGD}" stroke="{GOLD_KANTE}" rx="6"/>')
        for i, zeile in enumerate(_umbruch(abschluss, 66)[:2]):
            teile.append(f'<text x="98" y="{hoehe-176+i*26}" fill="{HELL}" font-size="21">'
                         f'{escape(zeile)}</text>')
    teile.append(_fuss(breite, hoehe))
    return "".join(teile), breite, hoehe
