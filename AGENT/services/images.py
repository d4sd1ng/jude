"""Bilder erzeugen und bearbeiten über die OpenAI-Images-API (gpt-image-2.5-flare).

Erzeugte und bearbeitete Bilder werden lokal unter ``Jude/images`` abgelegt, mit
einer Metadaten-JSON pro Bild (Prompt, Größe, Quelle, Zeit). So bleibt die
Herkunft nachvollziehbar, auch wenn die Generierung in der Cloud passiert.
"""

from __future__ import annotations

import base64
import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as _FutureTimeout
from datetime import datetime, timezone

import requests

from core.paths import IMAGES_DIR

_API_BASE = "https://api.openai.com/v1/images"
_ALLOWED_SIZES = {"1024x1024", "1024x1536", "1536x1024", "auto"}

# generate()/edit() riefen die OpenAI-API bisher direkt auf, an
# ModelRouter.call_llm() (der einzige Ort, der Kosten nach model_usage
# schreibt und das Monatsbudget fuehrt) komplett vorbei - jedes erzeugte oder
# bearbeitete Bild war fuer Judes eigene Kostenrechnung unsichtbar. Gefunden
# 12./13.09.2026: Tinos echte OpenAI-Rechnung zeigte $43.21 in den letzten 13
# Tagen, Judes eigene Aufzeichnung (model_usage) nur $26.82 - die fehlenden
# ~$16 waren genau diese Bildkosten, ueber 60 generate_image-Laeufe allein
# diesen Monat (Tino: "ah fuck off are u serious?"). Preise je 1M Token
# (developers.openai.com/api/docs/guides/image-cost-calculator, 11.09.2026
# abgerufen) - dasselbe Token-Modell wie gpt-image-1, "flare"/"sunburst"
# nicht separat gelistet, daher dieselben Saetze uebernommen.
_BILD_PREIS_TEXT_INPUT_JE_1M = 5.0
_BILD_PREIS_BILD_INPUT_JE_1M = 10.0
_BILD_PREIS_BILD_OUTPUT_JE_1M = 40.0


def _bildkosten_erfassen(data: dict, model: str) -> None:
    """Erfasst die tatsaechlichen Token-Kosten eines Bildaufrufs in
    model_usage - derselbe Ort, den ModelRouter.budget_used bei jedem
    Neustart aufsummiert (siehe Kommentar oben, warum das bisher fehlte).
    Schweigt bei fehlenden Nutzungsdaten oder DB-Fehlern, statt die eigentliche
    Bildgenerierung wegen einer Nebensache scheitern zu lassen."""
    from contextlib import suppress
    usage = data.get("usage") or {}
    if not usage:
        return
    with suppress(Exception):
        from services.routing_data import ModelUsageRepository
        details = usage.get("input_tokens_details") or {}
        text_tokens = int(details.get("text_tokens", 0))
        bild_input_tokens = int(details.get("image_tokens", 0))
        output_tokens = int(usage.get("output_tokens", 0))
        kosten = ((text_tokens * _BILD_PREIS_TEXT_INPUT_JE_1M)
                 + (bild_input_tokens * _BILD_PREIS_BILD_INPUT_JE_1M)
                 + (output_tokens * _BILD_PREIS_BILD_OUTPUT_JE_1M)) / 1_000_000
        ModelUsageRepository().insert(
            datetime.now(timezone.utc).isoformat(), "openai", model,
            text_tokens + bild_input_tokens, output_tokens, 0, 0, 0,
            "standard", "bild", 1.0, None, kosten)

# requests' eigenes 'timeout' ist KEIN echtes Wanduhr-Limit fuer den ganzen
# Aufruf - es setzt nur eine Frist fuer Verbindungsaufbau UND JEDEN einzelnen
# Lesevorgang neu, nicht fuer die Gesamtdauer. Solange der Server ueberhaupt
# irgendwelche Bytes schickt (z.B. periodische Keep-Alive-Daten), verlaengert
# sich die Wartezeit unbegrenzt weiter. Gemessen 11.09.2026: designer haengte
# 13+ Minuten in generate_image fest, obwohl self.timeout=180 gesetzt war -
# kein Fehler, kein Log, einfach ein Lauf, der nie zu Ende ging, bis der
# gesamte Server neu gestartet wurde. Dieser Wrapper erzwingt eine echte,
# harte Gesamtfrist ueber einen separaten Thread: die eigentliche Anfrage
# darf so lange laufen, wie sie will, aber der AUFRUFER wartet hoechstens
# 'frist' Sekunden und bekommt danach einen klaren Fehler statt eines
# endlosen Haengers.
_ausfuehrer = ThreadPoolExecutor(max_workers=8, thread_name_prefix="bild-anfrage")


def _mit_harter_frist(funktion, frist: float):
    future = _ausfuehrer.submit(funktion)
    try:
        return future.result(timeout=frist)
    except _FutureTimeout:
        raise TimeoutError(
            f"Keine Antwort innerhalb von {frist:.0f}s - die Anfrage laeuft im "
            f"Hintergrund evtl. weiter, wird hier aber als fehlgeschlagen "
            f"gewertet, statt den Aufrufer unbegrenzt warten zu lassen.")


class ImageService:
    def __init__(self, model: str | None = None, timeout: int = 180):
        # gpt-image-1 (11.09.2026 als veraltet erkannt, developers.openai.com/
        # api/docs/guides/image-generation nennt gpt-image-2.5-sunburst
        # (Editierpraezision) und gpt-image-2.5-flare (schnelle Alltags-
        # generierung) als aktuelle Modelle) - flare passt zu designers
        # tatsaechlichem Einsatz (laufende Post-/Grafik-Motive, keine
        # praezise Bildbearbeitung).
        self.model = model or os.getenv("JUDE_IMAGE_MODEL", "gpt-image-2.5-flare")
        self.timeout = timeout

    # --------------------------------------------------------------- intern

    @staticmethod
    def _require_key() -> str:
        key = os.getenv("OPENAI_API_KEY")
        if not key:
            raise RuntimeError("Bildfunktionen benötigen OPENAI_API_KEY in AGENT/.env.")
        return key

    @staticmethod
    def _norm_size(size: str | None) -> str:
        size = (size or "1024x1024").strip()
        if size not in _ALLOWED_SIZES:
            raise ValueError(f"Ungültige Größe. Erlaubt: {', '.join(sorted(_ALLOWED_SIZES))}.")
        return size

    def _save(self, b64: str, prompt: str, size: str, kind: str, source_name: str | None = None) -> dict:
        IMAGES_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        name = f"{stamp}_{kind}_{uuid.uuid4().hex[:8]}.png"
        path = IMAGES_DIR / name
        path.write_bytes(base64.b64decode(b64))
        meta = {"file": name, "kind": kind, "prompt": prompt, "size": size, "model": self.model,
                "source": "OpenAI", "based_on": source_name,
                "created_at": datetime.now(timezone.utc).isoformat()}
        path.with_suffix(".json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"path": str(path), **meta}

    @staticmethod
    def _first_b64(data: dict) -> str:
        items = data.get("data") or []
        if not items or "b64_json" not in items[0]:
            raise RuntimeError("Bild-API lieferte keine Bilddaten.")
        return items[0]["b64_json"]

    # ---------------------------------------------------------------- API

    def generate(self, prompt: str, size: str | None = None, marke: bool = True) -> dict:
        prompt = (prompt or "").strip()
        if not prompt:
            raise ValueError("Für die Bilderzeugung wird ein Prompt benötigt.")
        size = self._norm_size(size)
        # Fest angehaengt statt nur dem Mitarbeiter aufgetragen: ein Prompt ohne
        # diese Zeilen erzeugte zuverlaessig beliebige, markenfremde Bilder.
        # marke=False nur fuer ausdruecklich private/markenfremde Anfragen.
        gesendeter_prompt = prompt
        if marke:
            from services.marke import BILD_STIL_SUFFIX
            gesendeter_prompt = prompt + BILD_STIL_SUFFIX
        response = _mit_harter_frist(lambda: requests.post(
            f"{_API_BASE}/generations",
            headers={"Authorization": f"Bearer {self._require_key()}"},
            # "quality" fehlte hier komplett - die API fiel auf ihren eigenen
            # Standard zurueck (nicht "high"). Jedes bisher erzeugte Nurovelle-
            # Bild (06.09.2026, Tino: "not finished and really cheap") lief
            # ueber genau diesen Aufruf ohne das Feld - unabhaengig von Motiv
            # oder Prompt-Text guenstiger/flacher gerendert als noetig.
            # "background" fehlte ebenso: styleguide.md verlangt transparenten
            # Hintergrund, und ohne dieses Feld verliess sich alles auf "auto" -
            # der Text im Prompt musste "transparenter Hintergrund" erwaehnen
            # UND das Modell musste das auch befolgen. Explizit gesetzt ist
            # zuverlaessiger als implizit erhofft (07.09.2026, dieselbe Lektion
            # wie bei "quality" oben).
            json={"model": self.model, "prompt": gesendeter_prompt, "size": size, "n": 1,
                  "quality": os.getenv("JUDE_IMAGE_QUALITY", "high"), "background": "transparent"},
            timeout=self.timeout,
        ), self.timeout + 30)
        response.raise_for_status()
        data = response.json()
        _bildkosten_erfassen(data, self.model)
        return self._save(self._first_b64(data), prompt, size, "generiert")

    def edit(self, image: bytes, prompt: str, filename: str = "bild.png",
             mask: bytes | None = None, size: str | None = None,
             background: str = "transparent") -> dict:
        prompt = (prompt or "").strip()
        if not prompt:
            raise ValueError("Für die Bildbearbeitung wird eine Anweisung benötigt.")
        if not image:
            raise ValueError("Es wurde kein Bild übergeben.")
        size = self._norm_size(size)
        files = [("image", (filename, image, "image/png"))]
        if mask:
            files.append(("mask", ("mask.png", mask, "image/png")))
        response = _mit_harter_frist(lambda: requests.post(
            f"{_API_BASE}/edits",
            headers={"Authorization": f"Bearer {self._require_key()}"},
            # Dieselben zwei Felder wie in generate() oben fehlten hier ebenso -
            # ein bearbeitetes Bild lief bislang weder mit expliziter Qualitaet
            # noch mit explizitem transparentem Hintergrund, sondern auf beider
            # API-eigenen Vorgaben. Gemessen 07.09.2026: ein per edit()
            # erzeugtes Bild kam vollstaendig deckend zurueck (kein
            # Alpha-Kanal), obwohl der Prompt "transparent" nirgends
            # ausschloss - implizit erhofft ist hier so wenig zuverlaessig wie
            # bei generate().
            # 'background' ist seit 13.09.2026 ein Parameter, nicht mehr fest
            # "transparent": eine echte, bereits freigegebene Hintergrund-
            # Aufnahme (austausch/.../karussell/empty_green/) zu bearbeiten,
            # OHNE ihren eigenen Hintergrund durch Transparenz zu ersetzen,
            # braucht "opaque" - der bisherige feste Wert haette genau die
            # Aufnahme zerstoert, die eigentlich wiederverwendet werden soll.
            data={"model": self.model, "prompt": prompt, "size": size, "n": 1,
                 "quality": os.getenv("JUDE_IMAGE_QUALITY", "high"), "background": background},
            files=files,
            timeout=self.timeout,
        ), self.timeout + 30)
        response.raise_for_status()
        data = response.json()
        _bildkosten_erfassen(data, self.model)
        return self._save(self._first_b64(data), prompt, size, "bearbeitet", source_name=filename)

    def list_recent(self, limit: int = 24) -> list[dict]:
        if not IMAGES_DIR.is_dir():
            return []
        metas = []
        for meta_file in sorted(IMAGES_DIR.glob("*.json"), reverse=True)[:limit]:
            try:
                metas.append(json.loads(meta_file.read_text(encoding="utf-8")))
            except Exception:
                continue
        return metas
