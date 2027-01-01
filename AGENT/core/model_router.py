"""Konfigurierbare Modellauswahl und Provider-Adapter."""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import re
from contextlib import suppress
import threading
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests
import yaml
from services.database import connection
from services.routing_data import ModelUsageRepository, RouteDecisionRepository

logger = logging.getLogger(__name__)

# Provider, die gerade mit 429 um sich werfen, 15 Minuten überspringen –
# OpenAI stand einen ganzen Tag auf 429 und kostete in jeder Kette einen
# vergeblichen Versuch samt Wartezeit.
_PROVIDER_429: dict[str, dict] = {}
_PROVIDER_429_LOCK = threading.Lock()
_SPERRDAUER_S = 900

# Muster für Fehler, die sich NIE von selbst lösen (leeres Guthaben, gesperrter
# Account) – anders als 429 (Rate-Limit, oft in Sekunden vorbei) lohnt sich
# hier kein zweiter Versuch. Gemessen 01.09.: ohne das hämmerte jeder einzelne
# Mitarbeiterlauf bis zu 10 Minuten lang alle drei Anthropic-Modelle frisch,
# weil ein 400 ("credit balance too low") die 429-Sperre nie auslöste.
# "requires a subscription" kam am 02.09. von Ollama Cloud (HTTP 402) fuer die
# grossen Modelle – ebenfalls nichts, was ein zweiter Versuch loest.
_DAUERHAFT_MUSTER = re.compile(
    r"credit balance|insufficient_quota|credit_balance_exhausted|billing"
    r"|requires a subscription"
    # Ollama Cloud's woechentliches Freikontingent: kein Rate-Limit, das nach
    # Minuten vorbei ist – blieb bisher unerkannt und wurde alle 15 Minuten
    # (_SPERRDAUER_S) neu versucht, ueber zwei Stunden lang, gemessen 03.09.2026.
    r"|weekly usage limit"
    # DeepSeeks eigene Formulierung fuer leeres Guthaben (HTTP 402) - traf
    # keins der obigen Muster und wurde dadurch bei JEDEM Tool-Schritt und
    # jedem verschachtelten delegate_to_agent-Aufruf erneut versucht (5x in
    # unter 10s beobachtet bei content -> write_copy -> redakteur, 03.09.2026).
    r"|insufficient balance", re.IGNORECASE)


def _ist_dauerhafter_fehler(exc: Exception) -> bool:
    return bool(_DAUERHAFT_MUSTER.search(str(exc)))


def _tagesende_ts() -> float:
    """Zeitstempel der nächsten lokalen Mitternacht."""
    jetzt = datetime.now().astimezone()
    mitternacht = (jetzt + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0)
    return mitternacht.timestamp()


def _provider_429_gesperrt(provider: str) -> bool:
    with _PROVIDER_429_LOCK:
        eintrag = _PROVIDER_429.get(provider)
        return bool(eintrag and eintrag.get("bis", 0) > time.time() and eintrag.get("zaehler", 0) >= 2)


def _provider_lock_spiegeln(provider: str, eintrag: dict | None) -> None:
    """Schreibt den In-Memory-Sperrstatus in provider_locks - reine Sichtbarkeit,
    nie der Pfad, der eine Sperre tatsaechlich durchsetzt (das bleibt
    _PROVIDER_429/_provider_429_gesperrt, in-memory und pro Prozess)."""
    with suppress(Exception):
        with connection() as db:
            if eintrag is None:
                db.execute("DELETE FROM provider_locks WHERE provider=?", (provider,))
                return
            bis = datetime.fromtimestamp(eintrag["bis"], tz=timezone.utc).isoformat() if eintrag.get("bis") else None
            grund = "kein Guthaben/Quota" if eintrag.get("tagessperre") else "wiederholte 429"
            db.execute(
                "INSERT INTO provider_locks(provider,locked_until,reason,counter,updated_at) VALUES(?,?,?,?,?) "
                "ON CONFLICT(provider) DO UPDATE SET locked_until=excluded.locked_until,"
                "reason=excluded.reason,counter=excluded.counter,updated_at=excluded.updated_at",
                (provider, bis, grund, eintrag.get("zaehler", 0), datetime.now(timezone.utc).isoformat()))


def _provider_429_merken(provider: str, war_429: bool, sofort: bool = False) -> None:
    with _PROVIDER_429_LOCK:
        if not war_429:
            _PROVIDER_429.pop(provider, None)
            _provider_lock_spiegeln(provider, None)
            return
        eintrag = _PROVIDER_429.setdefault(provider, {"zaehler": 0, "bis": 0, "tagessperre": False})
        eintrag["zaehler"] = 2 if sofort else eintrag["zaehler"] + 1
        if eintrag["zaehler"] < 2:
            return
        # Leeres Guthaben lädt sich nicht von selbst wieder auf: einmal geprüft
        # reicht für den Tag. Ein 429 (Rate-Limit) ist dagegen oft nach Minuten
        # vorbei und bleibt bei der kurzen Sperre.
        bis = _tagesende_ts() if sofort else time.time() + _SPERRDAUER_S
        if bis <= eintrag["bis"]:
            return                          # laufende Sperre nie verkürzen
        eintrag["bis"] = bis
        if sofort and not eintrag.get("tagessperre"):
            eintrag["tagessperre"] = True
            logger.warning(
                "Provider %s bis Mitternacht gesperrt (kein Guthaben/Quota). "
                "Nach dem Aufladen: Jude neu starten oder provider_sperre_aufheben(%r).",
                provider, provider)
        _provider_lock_spiegeln(provider, eintrag)


def provider_gesperrt(provider: str) -> bool:
    """Ist dieser Provider gerade gesperrt (429 oder leeres Guthaben)?"""
    return _provider_429_gesperrt(provider)


def _provider_locks_laden() -> None:
    """_PROVIDER_429 aus provider_locks wiederherstellen.

    _PROVIDER_429 lebt nur im Prozessspeicher - jeder Neustart leerte es,
    obwohl provider_locks (die Sichtbarkeits-Spiegelung) den Zustand noch
    kannte. Ergebnis: ein Provider mit leerem Guthaben, schon einmal bis
    Mitternacht gesperrt, wurde nach JEDEM Neustart erneut angefragt und
    scheiterte erneut, bevor die Sperre wieder griff - bei mehreren
    Neustarts pro Nacht (11./12.09.2026: mehrfach fuer Konfigaenderungen
    neu gestartet, waehrend OpenAI/Anthropic beide ohne Guthaben waren)
    kostete das jedes Mal einen vergeblichen Versuch samt Wartezeit fuer
    jede Modellkette, die den Provider enthielt."""
    with suppress(Exception):
        with connection() as db:
            zeilen = db.execute(
                "SELECT provider, locked_until, reason, counter FROM provider_locks"
            ).fetchall()
        jetzt = time.time()
        with _PROVIDER_429_LOCK:
            for zeile in zeilen:
                if not zeile["locked_until"]:
                    continue
                bis = datetime.fromisoformat(zeile["locked_until"]).timestamp()
                if bis <= jetzt:
                    continue                        # Sperre ist laengst abgelaufen
                _PROVIDER_429[zeile["provider"]] = {
                    "zaehler": max(int(zeile["counter"] or 0), 2),
                    "bis": bis,
                    "tagessperre": zeile["reason"] == "kein Guthaben/Quota",
                }


def provider_sperre_aufheben(provider: str | None = None) -> None:
    """Sperre eines Providers (oder aller) manuell aufheben – z. B. nach dem Aufladen."""
    with _PROVIDER_429_LOCK:
        if provider is None:
            betroffene = list(_PROVIDER_429)
            _PROVIDER_429.clear()
            for name in betroffene:
                _provider_lock_spiegeln(name, None)
        else:
            _PROVIDER_429.pop(provider, None)
            _provider_lock_spiegeln(provider, None)


def provider_sperren_uebersicht() -> list[dict]:
    """Sperrstatus je Provider, der schon einmal einen 429/Dauerfehler hatte –
    fuer eine GUI/API-Ansicht, ohne dass irgendwer den Prozess neu starten muss,
    nur um nachzusehen, was gerade gesperrt ist. Provider ohne jeden Eintrag
    waren noch nie gesperrt und tauchen hier nicht auf."""
    now = time.time()
    with _PROVIDER_429_LOCK:
        items = [(k, copy.deepcopy(v)) for k, v in _PROVIDER_429.items()]
    ergebnis = []
    for provider, eintrag in sorted(items):
        gesperrt = bool(eintrag.get("bis", 0) > now and eintrag.get("zaehler", 0) >= 2)
        ergebnis.append({
            "provider": provider,
            "gesperrt": gesperrt,
            "bis": (datetime.fromtimestamp(eintrag["bis"], tz=timezone.utc).isoformat()
                    if gesperrt else None),
            "grund": ("kein_guthaben_oder_quota" if eintrag.get("tagessperre")
                      else "rate_limit") if gesperrt else None,
            "zaehler": eintrag.get("zaehler", 0),
        })
    return ergebnis


@dataclass(frozen=True)
class ModelSpec:
    name: str
    provider: str
    model_name: str
    cost_input: float
    cost_cached_input: float
    cost_output: float
    latency: int
    max_tokens: int
    context_length: int
    tags: list[str]
    priority: int = 5
    weight: float = 1.0
    reasoning_effort: str | None = None
    think: bool | None = None
    # Wie lange Ollama das Modell nach dem Aufruf im VRAM behält. Ollamas
    # Standard sind 5 Minuten; danach kostet der nächste Aufruf das erneute
    # Laden. Gemessen 02.09.2026 für qwen3:8b: kalt 7,50 s Ladezeit (8,93 s
    # gesamt), warm 0,33 s (1,37 s gesamt). Zahl = Sekunden, -1 = dauerhaft
    # halten; als String nur mit Einheit ("60s"), sonst lehnt Ollama mit
    # "time: missing unit in duration" ab.
    keep_alive: str | int | None = None


class ComplexityEstimator:
    COMPLEX_KEYWORDS = (
        "analysiere", "vergleiche", "ausführlich", "programmiere", "debugge",
        "wissenschaftlich", "architect", "implement", "analyse", "compare",
    )

    @classmethod
    def estimate(cls, prompt: str) -> int:
        words = len(prompt.split())
        score = 1 + (words > 10) + (words > 40) + (words > 100) * 2
        score += min(3, sum(keyword in prompt.lower() for keyword in cls.COMPLEX_KEYWORDS))
        score += "?" in prompt
        return max(1, min(10, int(score)))


class ProviderAdapter(ABC):
    @abstractmethod
    def call(self, spec: ModelSpec, messages: list[dict], tools: list[dict] | None = None) -> dict:
        """Rufe den Provider auf und liefere eine normalisierte Assistentenantwort."""


def _antwort_pruefen(response: requests.Response) -> None:
    """Wirft mit dem Fehlertext aus dem Rumpf, nicht nur dem Statuscode.

    Vier der fuenf Adapter loesten das bereits einzeln (siehe die
    Kommentare bei OpenAIAdapter/AnthropicAdapter: ein bloßes
    ``raise_for_status()`` zeigt nur "400 Bad Request", der eigentliche
    Grund - "insufficient_quota", "credit balance too low" - steht im
    Rumpf. Ohne ihn erkennt ``_ist_dauerhafter_fehler()`` unten nie eine
    echte Dauersperre und der Provider wird alle 15 Minuten sinnlos erneut
    versucht. GoogleAdapter hatte diese Korrektur bisher NICHT erhalten
    (bloßes ``response.raise_for_status()``) - vereinheitlicht mit dieser
    Funktion, damit ein neuer Adapter dieselbe Faustregel nicht erneut
    einzeln lernen muss."""
    if response.ok:
        return
    raise requests.HTTPError(
        f"{response.status_code} {response.reason} für {response.url}: {response.text[:400]}",
        response=response)


def _werkzeug_text(content: Any) -> str:
    """Textform eines Werkzeug-Ergebnisses.

    Bild-Anlagen (vorlage_ansehen) sind Blocklisten, die nur der Anthropic-
    Adapter als Bilder senden kann; alle anderen Anbieter bekommen den
    Textersatz, sonst landet Base64-Müll im Prompt."""
    if isinstance(content, dict) and "_bildbloecke" in content:
        return str(content.get("text")
                   or "[Bild-Anlage – dieses Modell kann sie nicht sehen]")
    return str(content or "")


class OllamaAdapter(ProviderAdapter):
    #: Der lokale llama-server bedient nur eine Anfrage gleichzeitig (-np 1
    #: beim Start). Ohne Kurzschluss wartete jeder Mitarbeiter, der auf diese
    #: letzte Reserve traf, erneut die volle timeout*retries-Zeit, bevor er
    #: aufgab - bei mehreren gleichzeitig wartenden Mitarbeitern (z.B. alle
    #: nach einem Neustart gleichzeitig wach) summierte sich das ueber
    #: mehrere Minuten pro Mitarbeiter (11.09.2026: Cloud-Budget fast
    #: erschoepft + Ollama-Cloud-Kontingent fuer den Monat aufgebraucht
    #: draengten das ganze Team auf dieses eine, ueberlastete Modell).
    #: Nach einer frischen Zeitueberschreitung wird fuer diese Zeitspanne
    #: der VERSUCH uebersprungen, WENN die Kette danach noch ein anderes
    #: Modell hat (die Entscheidung dazu trifft _execute_chain, nicht diese
    #: Klasse - siehe kuerzlich_ausgefallen() unten). Steht dieses Modell als
    #: letzte Stufe da, wird NIE uebersprungen: ein sofortiger Fehlschlag
    #: waere dann kein schnellerer Fehlschlag, sondern ein garantierter statt
    #: eines moeglichen (wenn auch langsamen) Erfolgs - genau der Fehler, den
    #: die erste Fassung dieses Kurzschlusses gemacht hat (12.09.2026, Tino:
    #: "die entiere routing is fucked up if any job fails because of
    #: exhausted model" - ein voruebergehend ausgelastetes Modell darf nie
    #: wie ein dauerhaft totes behandelt werden, wenn es die letzte Chance ist).
    _KUEHLZEIT_NACH_TIMEOUT_SEC = 20.0

    def __init__(self, base_url: str, timeout_seconds: int = 60, num_retries: int = 2):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout_seconds
        self.retries = num_retries
        self._letzter_timeout: float = 0.0

    def kuerzlich_ausgefallen(self) -> bool:
        """True, wenn der letzte Aufruf innerhalb der Kuehlzeit per
        Zeitueberschreitung scheiterte - nur eine Auskunft, keine Sperre.
        _execute_chain entscheidet, ob das reicht, um diesen Versuch zu
        ueberspringen (siehe Klassenkommentar oben)."""
        return bool(self._letzter_timeout and
                   time.monotonic() - self._letzter_timeout < self._KUEHLZEIT_NACH_TIMEOUT_SEC)

    def available_models(self) -> set[str]:
        response = requests.get(f"{self.base_url}/api/tags", timeout=3)
        response.raise_for_status()
        return {item["name"] for item in response.json().get("models", [])}

    def call(self, spec: ModelSpec, messages: list[dict], tools: list[dict] | None = None) -> dict:
        # Dieselbe Umwandlung wie im OpenAI-kompatiblen Adapter, hier bisher
        # gefehlt: kam ein frueherer Zug dieses Gespraechs von einem Anbieter,
        # der Argumente als JSON-String liefert/speichert, wies Ollama den
        # Verlauf mit "Value looks like object, but can't find closing '}'
        # symbol" ab, sobald es als letzte Stufe erreicht wurde (gemessen
        # 03.09.2026 bei redakteur, 9 Werkzeugaufrufe tief). Tief kopieren,
        # damit auch hier nichts am geteilten Gespraechsverlauf haengen bleibt.
        outgoing: list[dict] = []
        for message in messages:
            if isinstance(message.get("content"), dict):
                message = {**message, "content": _werkzeug_text(message["content"])}
            item = copy.deepcopy(dict(message))
            for call in item.get("tool_calls", []) or []:
                arguments = call.get("function", {}).get("arguments")
                if isinstance(arguments, str):
                    try:
                        call["function"]["arguments"] = json.loads(arguments or "{}")
                    except json.JSONDecodeError:
                        call["function"]["arguments"] = {}
            outgoing.append(item)
        messages = outgoing
        from services.chat_progress import active, emit
        live_progress = active()
        payload: dict[str, Any] = {
            "model": spec.model_name,
            "messages": messages,
            "stream": live_progress,
            "options": {"num_ctx": spec.context_length, "num_predict": spec.max_tokens},
        }
        if tools:
            payload["tools"] = tools
        if spec.think is not None:
            payload["think"] = spec.think
        if spec.keep_alive is not None:
            payload["keep_alive"] = spec.keep_alive
        last_error: Exception | None = None
        for _ in range(self.retries + 1):
            try:
                if live_progress:
                    response = requests.post(f"{self.base_url}/api/chat", json=payload, timeout=self.timeout, stream=True)
                else:
                    response = requests.post(f"{self.base_url}/api/chat", json=payload, timeout=self.timeout)
                _antwort_pruefen(response)
                if live_progress:
                    content, thinking, calls = [], [], []
                    data = {}
                    completed = False
                    try:
                        for line in response.iter_lines():
                            if not line:
                                continue
                            data = json.loads(line)
                            if data.get("error"):
                                raise ValueError("Ollama-Stream meldet einen Fehler.")
                            part = data.get("message", {})
                            if part.get("thinking"):
                                thinking.append(part["thinking"])
                                emit("thinking", part["thinking"], spec.name)
                            if part.get("content"):
                                content.append(part["content"])
                            calls.extend(part.get("tool_calls") or [])
                            if data.get("done"):
                                completed = True
                        if not completed:
                            raise ValueError("Ollama-Stream vorzeitig beendet.")
                    finally:
                        response.close()
                    message = {"role": "assistant", "content": "".join(content)}
                    if calls:
                        message["tool_calls"] = calls
                else:
                    data = response.json()
                    message = data.get("message", {})
                message["usage"] = {
                    "input_tokens": data.get("prompt_eval_count", 0),
                    "output_tokens": data.get("eval_count", 0),
                }
                if isinstance(message.get("content"), str):
                    # Qwen3 & Co. liefern Denkblöcke im Klartext; die gehören nicht in die Antwort.
                    for thought in re.findall(r"<think>(.*?)</think>", message["content"], flags=re.S):
                        emit("thinking", thought, spec.name)
                    message["content"] = re.sub(r"<think>.*?</think>\s*", "", message["content"], flags=re.S)
                return message
            except (requests.RequestException, ValueError) as exc:
                last_error = exc
                if isinstance(exc, requests.exceptions.Timeout):
                    self._letzter_timeout = time.monotonic()
        raise RuntimeError(f"Ollama-Aufruf fehlgeschlagen: {last_error}")


class OpenAIAdapter(ProviderAdapter):
    def __init__(self, base_url: str, timeout_seconds: int = 30, **_: Any):
        self.url = f"{base_url.rstrip('/')}/responses"
        self.timeout = timeout_seconds

    def call(self, spec: ModelSpec, messages: list[dict], tools: list[dict] | None = None) -> dict:
        input_items: list[dict] = []
        for message in messages:
            role = message.get("role")
            if role == "tool":
                input_items.append({"type": "function_call_output", "call_id": message.get("tool_call_id", ""),
                                    "output": _werkzeug_text(message.get("content", ""))})
                continue
            if message.get("content"):
                input_items.append({"role": role, "content": _werkzeug_text(message["content"])})
            if role == "assistant":
                for call in message.get("tool_calls", []):
                    function = call["function"]
                    arguments = function.get("arguments", {})
                    input_items.append({"type": "function_call", "call_id": call.get("id", ""),
                                        "name": function["name"],
                                        "arguments": arguments if isinstance(arguments, str) else json.dumps(arguments)})
        payload: dict[str, Any] = {"model": spec.model_name, "input": input_items,
                                   "max_output_tokens": spec.max_tokens, "store": False,
                                   "service_tier": os.getenv("OPENAI_SERVICE_TIER", "default")}
        if spec.reasoning_effort:
            payload["reasoning"] = {"effort": spec.reasoning_effort, "context": "current_turn"}
        if tools:
            payload["tools"] = [{"type": "function", "name": item["function"]["name"],
                                 "description": item["function"]["description"],
                                 "parameters": item["function"]["parameters"]} for item in tools]
        response = requests.post(
            self.url, json=payload,
            headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"}, timeout=self.timeout,
        )
        _antwort_pruefen(response)
        data = response.json()
        text_parts, calls = [], []
        for item in data.get("output", []):
            if item.get("type") == "message":
                text_parts.extend(part.get("text", "") for part in item.get("content", [])
                                  if part.get("type") in {"output_text", "text"})
            elif item.get("type") == "function_call":
                calls.append({"id": item.get("call_id") or item.get("id", ""), "type": "function",
                              "function": {"name": item["name"], "arguments": item.get("arguments", "{}")}})
        result: dict[str, Any] = {"role": "assistant", "content": "".join(text_parts)}
        if calls:
            result["tool_calls"] = calls
        usage = data.get("usage", {})
        cached = usage.get("input_tokens_details", {}).get("cached_tokens", 0)
        result["usage"] = {"input_tokens": usage.get("input_tokens", 0),
                           "uncached_input_tokens": max(0, usage.get("input_tokens", 0) - cached),
                           "cached_input_tokens": cached, "output_tokens": usage.get("output_tokens", 0),
                           "reasoning_tokens": usage.get("output_tokens_details", {}).get("reasoning_tokens", 0),
                           "service_tier": data.get("service_tier", "standard"), "tariff": "standard"}
        return result


class OpenAICompatAdapter(ProviderAdapter):
    """Chat-Completions-Format für OpenAI-kompatible Anbieter (OpenRouter, Groq, DeepSeek …)."""

    def __init__(self, base_url: str, api_key_env: str, timeout_seconds: int = 60,
                 extra_headers: dict[str, str] | None = None, **_: Any):
        self.url = f"{base_url.rstrip('/')}/chat/completions"
        self.api_key_env = api_key_env
        self.timeout = timeout_seconds
        self.extra_headers = extra_headers or {}

    def call(self, spec: ModelSpec, messages: list[dict], tools: list[dict] | None = None) -> dict:
        # Tief kopieren: dict(message) waere nur eine flache Kopie – die
        # tool_calls darin sind dieselben Objekte wie im echten Gespraechsverlauf.
        # Das Umschreiben der Argumente in JSON-Strings traf damit das Original,
        # und jede nachfolgende Fallback-Stufe (Ollama, Anthropic) wies den so
        # veraenderten Verlauf mit HTTP 400 ab.
        outgoing: list[dict] = []
        for message in messages:
            if isinstance(message.get("content"), dict):
                message = {**message, "content": _werkzeug_text(message["content"])}
            item = copy.deepcopy(dict(message))
            for call in item.get("tool_calls", []) or []:
                arguments = call.get("function", {}).get("arguments")
                if not isinstance(arguments, str):
                    call["function"]["arguments"] = json.dumps(arguments or {})
                # Ollama laesst 'type' und 'id' weg, OpenAI-kompatible Anbieter
                # verlangen beides. Ohne das brach der Wechsel von einer lokalen
                # Stufe zurueck in die Cloud mit HTTP 400 ab.
                call.setdefault("type", "function")
                if not call.get("id"):
                    call["id"] = f"call_{uuid.uuid4().hex[:12]}"
            item.pop("usage", None)
            outgoing.append(item)
        payload: dict[str, Any] = {"model": spec.model_name, "messages": outgoing,
                                   "max_tokens": spec.max_tokens, "stream": False}
        if tools:
            payload["tools"] = tools
        response = requests.post(
            self.url, json=payload,
            headers={"Authorization": f"Bearer {os.environ[self.api_key_env]}", **self.extra_headers},
            timeout=self.timeout,
        )
        _antwort_pruefen(response)
        data = response.json()
        message = data.get("choices", [{}])[0].get("message", {})
        result: dict[str, Any] = {"role": "assistant", "content": message.get("content") or ""}
        if message.get("tool_calls"):
            # OpenAI-kompatible Anbieter liefern die Argumente als JSON-String.
            # So gespeichert bricht jeder spaetere Ollama-Aufruf mit
            # "Value looks like object, but can't find closing '}' symbol" ab.
            # Deshalb hier einmal zurueck in ein Objekt wandeln.
            calls = copy.deepcopy(message["tool_calls"])
            for call in calls:
                arguments = call.get("function", {}).get("arguments")
                if isinstance(arguments, str):
                    try:
                        call["function"]["arguments"] = json.loads(arguments or "{}")
                    except json.JSONDecodeError:
                        call["function"]["arguments"] = {}
            result["tool_calls"] = calls
        usage = data.get("usage", {}) or {}
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
        result["usage"] = {"input_tokens": usage.get("prompt_tokens", 0),
                           "uncached_input_tokens": max(0, usage.get("prompt_tokens", 0) - cached),
                           "cached_input_tokens": cached,
                           "output_tokens": usage.get("completion_tokens", 0), "tariff": "standard"}
        return result


class AnthropicAdapter(ProviderAdapter):
    def __init__(self, base_url: str, timeout_seconds: int = 30, **_: Any):
        self.url = f"{base_url.rstrip('/')}/messages"
        self.timeout = timeout_seconds

    def call(self, spec: ModelSpec, messages: list[dict], tools: list[dict] | None = None) -> dict:
        system = "\n".join(str(m["content"]) for m in messages if m["role"] == "system")
        chat: list[dict] = []
        for message in messages:
            if message["role"] == "user":
                chat.append({"role": "user", "content": message.get("content", "")})
            elif message["role"] == "assistant":
                blocks: list[dict] = []
                if message.get("content"):
                    blocks.append({"type": "text", "text": message["content"]})
                for call in message.get("tool_calls", []):
                    function = call["function"]
                    blocks.append({"type": "tool_use", "id": call["id"], "name": function["name"],
                                   "input": function["arguments"]})
                chat.append({"role": "assistant", "content": blocks or ""})
            elif message["role"] == "tool":
                inhalt = message["content"]
                # Bild-Anlagen als echte Bildblöcke – Haiku & Co. SEHEN damit
                # die Vorlagen, statt eine Textbeschreibung zu raten.
                if isinstance(inhalt, dict) and "_bildbloecke" in inhalt:
                    inhalt = inhalt["_bildbloecke"]
                chat.append({"role": "user", "content": [{
                    "type": "tool_result", "tool_use_id": message["tool_call_id"], "content": inhalt,
                }]})
        payload: dict[str, Any] = {"model": spec.model_name, "messages": chat, "max_tokens": spec.max_tokens,
                                   # Auto-Caching: Cache-Punkt auf dem letzten cachebaren Block. Ohne das
                                   # zahlte jede Werkzeug-Runde den kompletten Verlauf (Briefings!) erneut
                                   # voll – gemessen 78k Input für eine Dokumentenprüfung. Cache-Reads
                                   # kosten 10 %; die Verbrauchsfelder liest der Adapter bereits aus.
                                   "cache_control": {"type": "ephemeral"},
                                   "service_tier": os.getenv("ANTHROPIC_SERVICE_TIER", "standard_only")}
        if system:
            payload["system"] = system
        if tools:
            payload["tools"] = [
                {"name": t["function"]["name"], "description": t["function"]["description"], "input_schema": t["function"]["parameters"]}
                for t in tools
            ]
        response = requests.post(self.url, json=payload, headers={
            "x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }, timeout=self.timeout)
        _antwort_pruefen(response)
        data = response.json()
        text = "".join(block.get("text", "") for block in data["content"] if block["type"] == "text")
        calls = [{"id": b["id"], "type": "function", "function": {"name": b["name"], "arguments": b["input"]}}
                 for b in data["content"] if b["type"] == "tool_use"]
        result: dict[str, Any] = {"role": "assistant", "content": text}
        if calls:
            result["tool_calls"] = calls
        usage = data.get("usage", {})
        result["usage"] = {"input_tokens": usage.get("input_tokens", 0),
                           "uncached_input_tokens": usage.get("input_tokens", 0),
                           "cached_input_tokens": usage.get("cache_read_input_tokens", 0),
                           "cache_write_tokens": usage.get("cache_creation_input_tokens", 0),
                           "output_tokens": usage.get("output_tokens", 0),
                           "service_tier": usage.get("service_tier", "standard"),
                           "tariff": f"{usage.get('service_tier', 'standard')}:{usage.get('speed', 'standard')}"}
        return result


class GoogleAdapter(ProviderAdapter):
    def __init__(self, base_url: str, timeout_seconds: int = 30, **_: Any):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout_seconds

    def call(self, spec: ModelSpec, messages: list[dict], tools: list[dict] | None = None) -> dict:
        contents = []
        system_parts = []
        for message in messages:
            role = message.get("role")
            if role == "system":
                system_parts.append(str(message.get("content", "")))
                continue
            if role == "tool":
                parts = [{"functionResponse": {"name": message.get("name", "tool"),
                                                "response": {"result": _werkzeug_text(message.get("content", ""))}}}]
                contents.append({"role": "user", "parts": parts})
                continue
            parts = []
            if message.get("content"):
                parts.append({"text": str(message["content"])})
            for call in message.get("tool_calls", []):
                function = call["function"]
                arguments = function.get("arguments", {})
                if isinstance(arguments, str):
                    import json
                    arguments = json.loads(arguments)
                parts.append({"functionCall": {"name": function["name"], "args": arguments}})
            if parts:
                contents.append({"role": "model" if role == "assistant" else "user", "parts": parts})
        url = f"{self.base_url}/models/{spec.model_name}:generateContent?key={os.environ['GOOGLE_API_KEY']}"
        payload: dict[str, Any] = {"contents": contents, "generationConfig": {"maxOutputTokens": spec.max_tokens}}
        if system_parts:
            payload["systemInstruction"] = {"parts": [{"text": "\n".join(system_parts)}]}
        if tools:
            payload["tools"] = [{"functionDeclarations": [{"name": item["function"]["name"],
                "description": item["function"]["description"], "parameters": item["function"]["parameters"]} for item in tools]}]
        response = requests.post(url, json=payload, timeout=self.timeout)
        _antwort_pruefen(response)
        data = response.json()
        parts = data["candidates"][0]["content"].get("parts", [])
        result: dict[str, Any] = {"role": "assistant", "content": "".join(item.get("text", "") for item in parts)}
        calls = [{"id": f"google-{index}", "type": "function", "function": {
            "name": item["functionCall"]["name"], "arguments": item["functionCall"].get("args", {})}}
            for index, item in enumerate(parts) if "functionCall" in item]
        if calls:
            result["tool_calls"] = calls
        usage = data.get("usageMetadata", {})
        cached = usage.get("cachedContentTokenCount", 0)
        result["usage"] = {"input_tokens": usage.get("promptTokenCount", 0),
                           "uncached_input_tokens": max(0, usage.get("promptTokenCount", 0) - cached),
                           "cached_input_tokens": cached, "output_tokens": usage.get("candidatesTokenCount", 0),
                           "reasoning_tokens": usage.get("thoughtsTokenCount", 0),
                           "service_tier": "standard", "tariff": "standard"}
        return result


class ModelRouter:
    def __init__(self, config_path: str | Path | None = None):
        self.last_context: dict | None = None
        path = Path(config_path) if config_path else Path(__file__).parents[1] / "config" / "models.yaml"
        with path.open(encoding="utf-8") as handle:
            self.config = yaml.safe_load(handle)
        self.models = {
            name: ModelSpec(
                name=name, provider=data["provider"], model_name=data["model_name"],
                cost_input=float(data["cost_per_1k_input"]),
                cost_cached_input=float(data.get("cost_per_1k_cached_input", data["cost_per_1k_input"])),
                cost_output=float(data["cost_per_1k_output"]),
                latency=int(data["avg_latency_ms"]), max_tokens=int(data["max_tokens"]),
                context_length=int(data["context_length"]), tags=list(data["tags"]),
                priority=int(data.get("priority", 5)), weight=float(data.get("weight", 1.0)),
                reasoning_effort=data.get("reasoning_effort"), think=data.get("think"),
                keep_alive=data.get("keep_alive"),
            ) for name, data in self.config["models"].items()
        }
        self.router_cfg = self.config["router"]
        providers = self.config.get("providers", {})
        self.adapters: dict[str, ProviderAdapter] = {
            "ollama": OllamaAdapter(**providers["ollama"]),
            "openai": OpenAIAdapter(**providers["openai"]),
            "anthropic": AnthropicAdapter(**providers["anthropic"]),
            "google": GoogleAdapter(**providers["google"]),
        }
        for name, settings in providers.items():
            if name not in self.adapters and settings.get("api_key_env"):
                self.adapters[name] = OpenAICompatAdapter(**settings)
        _provider_locks_laden()
        month = datetime.now(timezone.utc).strftime("%Y-%m")
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self._route_repo = RouteDecisionRepository()
        self._usage_repo = ModelUsageRepository()
        self.budget_used = self._usage_repo.monthly_total(month)
        # Optionales, zusaetzliches Netz je Provider (Abschnitt 3 des AI-Router-
        # Plans) - solange kein Provider in providers:<name>.budget_*_usd einen
        # Wert setzt, greift ausschliesslich das bestehende globale Monatsbudget
        # oben. self._provider_day_reset_ts wird bei jedem Aufruf geprueft und
        # setzt _provider_daily_used bei Mitternacht zurueck, ohne Neustart.
        self._provider_monthly_used: dict[str, float] = self._usage_repo.provider_monthly_totals(month)
        self._provider_daily_used: dict[str, float] = self._usage_repo.provider_daily_totals(today)
        self._provider_day_reset_ts = _tagesende_ts()
        self.budget_limit = float(os.getenv(
            "JUDE_CLOUD_BUDGET_USD", self.router_cfg["budget_limit_monthly_usd"]
        ))
        self.request_cost_limit = float(os.getenv(
            "JUDE_CLOUD_REQUEST_LIMIT_USD", self.router_cfg.get("request_cost_limit_usd", 1.0)
        ))
        self.paid_models_enabled = os.getenv("JUDE_PAID_MODELS_ENABLED", "true").casefold() in {
            "1", "true", "yes", "ja", "on",
        }
        from services.chat_progress import InteractiveModelLock
        self._call_lock = InteractiveModelLock()
        self._letztes_lokales: ModelSpec | None = None
        self._task_lock = threading.RLock()
        self._active_tasks = 0
        self._shutdown = threading.Event()

    def begin_task(self) -> None:
        with self._task_lock:
            self._active_tasks += 1

    def end_task(self) -> None:
        with self._task_lock:
            self._active_tasks -= 1
            idle = self._active_tasks == 0
        if idle and not self._shutdown.is_set():
            try:
                self.restore_standard_model()
            except Exception as exc:
                # Ein Ladefehler darf weder die eigentliche Antwort noch deren
                # Fehler verdecken. Der Waermewaechter versucht es spaeter erneut.
                logger.warning("Rueckkehr zum Standardmodell fehlgeschlagen: %s", exc)

    def restore_standard_model(self, *, check_loaded: bool = False) -> None:
        standard = self.models.get(self.router_cfg.get("standard_model", ""))
        adapter = self.adapters.get("ollama")
        if not adapter or not standard or standard.provider != "ollama":
            return
        with self._call_lock, self._task_lock:
            if self._shutdown.is_set() or self._active_tasks:
                return
            if check_loaded:
                response = requests.get(f"{adapter.base_url}/api/ps", timeout=5)
                response.raise_for_status()
                if any(m.get("name") == standard.model_name for m in response.json().get("models", [])):
                    self._letztes_lokales = standard
                    return
            elif self._letztes_lokales in (None, standard):
                return
            requests.post(f"{adapter.base_url}/api/chat", timeout=30, json={
                "model": standard.model_name, "messages": [], "stream": False,
                "keep_alive": standard.keep_alive,
                "options": {"num_ctx": standard.context_length},
            }).raise_for_status()
            self._letztes_lokales = standard
            logger.info("Standardmodell %s wieder bereit.", standard.model_name)

    def shutdown(self) -> None:
        self._shutdown.set()

    def vorwaermen(self, intervall_s: int = 60) -> None:
        """Dolphin im Leerlauf bereithalten, auch nach Werkzeug-Auftraegen.

        Das zuletzt verwendete Werkzeugmodell ist kein neuer Standard. Waehrend
        eines Auftrags bleibt es unangetastet; erst im Leerlauf wird Dolphin geladen.
        """
        def _schleife() -> None:
            while not self._shutdown.is_set():
                try:
                    self.restore_standard_model(check_loaded=True)
                except Exception as exc:
                    logger.warning("Vorwaermen fehlgeschlagen: %s", exc)
                self._shutdown.wait(intervall_s)

        threading.Thread(target=_schleife, name="modell-vorwaermen", daemon=True).start()

    def provider_selbstheilung(self, intervall_s: int = 600) -> None:
        """Prueft regelmaessig, ob ein wegen leerem Guthaben/Quota gesperrter
        Provider (_PROVIDER_429-Eintrag mit tagessperre=True) wieder
        funktioniert, statt auf Mitternacht oder einen manuellen Neustart zu
        warten (Abschnitt 4.3 des AI-Router-Plans - Zielbild: 'alle vier
        Provider stundenlang gesperrt' behebt sich selbst). Ein gewoehnlicher
        429 (Rate-Limit, kurze Sperre) heilt schon von selbst nach
        _SPERRDAUER_S und wird hier bewusst nicht extra angestossen."""
        def _schleife() -> None:
            while not self._shutdown.wait(intervall_s):
                if not self.paid_models_enabled:
                    continue
                for provider, eintrag in list(_PROVIDER_429.items()):
                    if self._shutdown.is_set():
                        return
                    if not eintrag.get("tagessperre"):
                        continue
                    kandidaten = [m for m in self.models.values() if m.provider == provider]
                    if not kandidaten:
                        continue
                    spec = min(kandidaten, key=lambda m: m.cost_input + m.cost_output)
                    try:
                        self.call_llm(spec, [{"role": "user", "content": "hallo"}])
                    except Exception as exc:
                        logger.debug("Selbstheilung fuer %s: weiterhin gesperrt (%s).", provider, exc)
                        continue
                    provider_sperre_aufheben(provider)
                    logger.info("Provider %s antwortet wieder - Sperre selbstaendig aufgehoben.", provider)

        threading.Thread(target=_schleife, name="provider-selbstheilung", daemon=True).start()

    # Handlungsabsicht: Verben, die auf eine auszuführende Aktion (Werkzeug) deuten,
    # nicht auf reines Erklären/Plaudern.
    _ACTIONABLE = re.compile(
        r"\b(?:diagnose|diagnostiziere|repariere|troubleshoot|repair|fix)\b|"
        r"\b(?:audio|mikrofon|microphone|sound|bluetooth|server|pi|netzwerk|network|service)\b"
        r".{0,60}\b(?:kaputt|defekt|ausgefallen|broken|failed|down|funktioniert nicht|geht nicht|not working|no sound)\b|"
        r"\b(führ(e|st)?\s+.*\s*aus|ausführen|starte|stoppe|erstelle|erzeuge|generiere|rendere|"
        r"prüfe|überprüfe|klone|committe|pushe?|pulle?|deploy|sende|schicke|lösche|entferne|"
        r"installiere|aktualisiere|richte\s+.*\bein|kümmere?\s+dich|öffne|lade\b|hol(e)?\b|"
        r"schalte|zeig(e)?\s+mir\s+(die|den|das|aktuelle)|liste|suche|schreibe\s+.*\b(datei|in)\b|"
        r"ssh|verbinde|run|execute|clone|create|delete|send|deploy|fetch|list|"
        # Betriebsfragen (Abnahme, Kontingent, Team-Ergebnisse) brauchen Werkzeuge –
        # ohne diese Begriffe blieb dolphin dran und schwafelte statt nachzusehen.
        r"abnahme|abnehmen|abzunehmen|freigeben|freigabe|approve|review|"
        r"kontingent|token|budget|verbraucht|verbrannt|burned|"
        r"team|mitarbeiter|austausch|generiert|generated|produziert|erzeugt|erledigt)\b",
        re.IGNORECASE,
    )

    def _is_actionable(self, prompt: str) -> bool:
        return bool(self._ACTIONABLE.search(prompt))

    def estimate_complexity(self, prompt: str) -> int:
        return ComplexityEstimator.estimate(prompt)

    @staticmethod
    def task_type(prompt: str) -> str:
        value = prompt.casefold()
        groups = {
            "code": ("code", "python", "javascript", "typescript", "debug", "test", "implement", "repository", "git "),
            "trading": ("ict", "smc", "trading", "ohlcv", "xau", "btc", "kill zone", "fvg"),
            "research": ("recherch", "quelle", "beleg", "fake", "news", "wissenschaft", "analyse"),
            "document": ("pdf", "dokument", "ocr", "bericht", "zusammenfassung"),
            "home": ("home assistant", "licht", "alexa", "growcontroller"),
            "medien": ("bild", "generier", "render", "blender", "foto", "zeichne", "male ", "3d", "szene",
                       "grafik", "icon", "logo", "bearbeite das bild", "beschreib", "was ist auf dem bild", "analysiere das bild", "erkenne"),
        }
        for kind, terms in groups.items():
            if any(term in value for term in terms):
                return kind
        return "allgemein"

    def _learned_adjustment(self, model: ModelSpec, task_type: str) -> float:
        stats = self._route_repo.feedback_stats(task_type, model.name)
        return float(stats["score"] or 0) * 4 if int(stats["n"]) >= 3 else 0.0

    def _provider_enabled(self, provider: str) -> bool:
        if provider == "ollama":
            return True
        key = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "google": "GOOGLE_API_KEY"}.get(
            provider) or self.config.get("providers", {}).get(provider, {}).get("api_key_env")
        return key is None or (self.paid_models_enabled and bool(os.getenv(key)))

    def select_model(self, prompt: str, allow_uncensored: bool = False, force_local: bool = False,
                     needs_tools: bool = False, strict_tools: bool = False) -> ModelSpec:
        task_type = self.task_type(prompt)
        candidates = [m for m in self.models.values() if self._provider_enabled(m.provider)]
        if force_local or self.budget_used >= self.budget_limit or self.router_cfg.get("local_first", True):
            candidates = [m for m in candidates if "lokal" in m.tags]
        if allow_uncensored:
            candidates = [m for m in candidates if "unzensiert" in m.tags]
        elif strict_tools or (needs_tools and (task_type != "allgemein" or self._is_actionable(prompt))):
            # strict_tools kommt von Sub-Agenten-Laeufen (core/agent.py: agent_name
            # != "jude") und erzwingt die Filterung ungeachtet der Heuristik unten -
            # ein Mitarbeiter-Dispatch ist nie "Plaudern", jeder solche Lauf braucht
            # echte Werkzeuge. Ohne das galt ein Dispatch-Text wie "Du hast offene
            # Revisionen - arbeite sie ab" als "allgemein" und nicht "actionable",
            # die Filterung wurde uebersprungen, local_dolphin (nicht werkzeugfaehig)
            # gewann per standard_bonus - der Lauf lieferte eine erfundene Antwort
            # ohne einen einzigen Werkzeugaufruf (content, 05.09.2026, Runde 1 der
            # ROI-Guide-Revision). Fuer Tinos eigenen Chat (agent_name == "jude")
            # bleibt needs_tools weiterhin nur ein weicher Hinweis: er hat immer
            # das volle Werkzeug-Set geladen, auch fuer "wie gehts dir" - reines
            # Plaudern soll trotzdem beim entspannten Standardmodell bleiben,
            # nicht bei jedem Toolset-Ladevorgang auf ein Tools-Modell zwangswechseln.
            tool_capable = [m for m in candidates if "tools" in m.tags]
            candidates = tool_capable or candidates
        if not candidates:
            raise ValueError("Kein passendes und aktiviertes Modell konfiguriert.")
        standard_name = self.router_cfg.get("standard_model")
        # Nur echte Werkzeug-/Code-/Medien-Anfragen dürfen das Tools-Modell (qwen) zur
        # Basis machen. Alles andere – Plaudern, Analyse, Kreatives – bleibt beim
        # unzensierten Standardmodell (dolphin).
        code_or_tools = (task_type in ("code", "medien")
                         or (needs_tools and (task_type != "allgemein" or self._is_actionable(prompt))))

        standard = self.models.get(standard_name)
        if not strict_tools and not code_or_tools and standard in candidates:
            return standard

        def score(model: ModelSpec) -> float:
            is_local = "lokal" in model.tags
            local_preference = 2 if is_local and self.router_cfg.get("prefer_local", True) else 0
            task_fit = 7 if task_type in model.tags else 4 if task_type == "allgemein" and "allgemein" in model.tags else 0
            uncensored_default = 2 if "unzensiert" in model.tags and not code_or_tools else 0
            standard_bonus = 6 if model.name == standard_name and not code_or_tools else 0
            return (local_preference + task_fit + uncensored_default + standard_bonus + model.priority
                    - model.latency / 300
                    - (model.cost_input + model.cost_output) * 100 + self._learned_adjustment(model, task_type)) * model.weight

        return max(candidates, key=score)

    def _resolve_fallbacks(self, selected: ModelSpec, allow_uncensored: bool,
                           needs_tools: bool = False) -> list[ModelSpec]:
        result = [selected]
        for entry in self.router_cfg.get("fallback_chain", []):
            matches = ([m for m in self.models.values() if entry[5:] in m.tags] if entry.startswith("tags:")
                       else [self.models[entry]] if entry in self.models else [])
            for model in sorted(matches, key=lambda item: item.priority, reverse=True):
                if model not in result and self._provider_enabled(model.provider):
                    # Ein Modell ohne 'tools' kann eine Werkzeugkette nicht
                    # bedienen – es beschreibt den Aufruf hoechstens. Gemessen:
                    # ein Lauf fiel auf dolphin3 zurueck und brauchte 679
                    # Sekunden fuer nichts. Solche Stufen gehoeren nicht in die
                    # Kette, sobald Werkzeuge im Spiel sind.
                    if needs_tools and "tools" not in model.tags:
                        continue
                    if not allow_uncensored or "unzensiert" in model.tags:
                        result.append(model)
        return result

    def _provider_budgets_zuruecksetzen_falls_noetig(self) -> None:
        if time.time() >= self._provider_day_reset_ts:
            self._provider_daily_used = {}
            self._provider_day_reset_ts = _tagesende_ts()

    def _provider_affordable(self, spec: ModelSpec, messages: list[dict]) -> bool:
        if spec.provider == "ollama":
            return True
        # Ein echtes 0-Kosten-Modell (lokales Ollama UEBER ollama_cloud, alle
        # fuenf Modelle auf demselben kostenlosen Konto) darf nie am Budget
        # scheitern - egal wie ausgeschoepft budget_used bereits ist, seine
        # Grenzkosten sind 0. Ohne diese Pruefung sperrte ein ausgeschoepftes
        # Budget auch die kostenlose Ollama-Cloud-Stufe mit, weil ihr Provider
        # ("ollama_cloud") nicht dem obigen "ollama" entspricht - der Fallback
        # landete dadurch beim quälend langsamen lokalen GPU-Modell statt bei
        # der genauso kostenlosen, aber ~100x schnelleren Cloud-Stufe (gemessen
        # 04.09.2026: budget_used 5.003 > budget_limit 5.0 sperrte alle fuenf
        # gpt-oss/nemotron/gemma-Ollama-Cloud-Modelle trotz cost=0.0).
        if spec.cost_input <= 0 and spec.cost_output <= 0:
            return True
        approximate_input = sum(len(str(item.get("content", ""))) for item in messages) // 4
        approximate_output = min(spec.max_tokens, 4096)
        estimate = (approximate_input * spec.cost_input + approximate_output * spec.cost_output) / 1000
        if estimate > self.request_cost_limit or self.budget_used + estimate > self.budget_limit:
            return False
        # Zusaetzliches, optionales Netz je Provider - nur aktiv, wenn
        # providers:<name> in models.yaml budget_daily_usd/budget_monthly_usd
        # setzt. Ohne diese Schluessel bleibt das globale Budget oben die
        # einzige Grenze, exakt wie vor diesem Abschnitt.
        self._provider_budgets_zuruecksetzen_falls_noetig()
        provider_cfg = self.config.get("providers", {}).get(spec.provider, {})
        tageslimit = provider_cfg.get("budget_daily_usd")
        monatslimit = provider_cfg.get("budget_monthly_usd")
        if tageslimit is not None and self._provider_daily_used.get(spec.provider, 0.0) + estimate > float(tageslimit):
            return False
        if monatslimit is not None and self._provider_monthly_used.get(spec.provider, 0.0) + estimate > float(monatslimit):
            return False
        return True

    def call_llm(self, spec: ModelSpec, messages: list[dict], tools: list[dict] | None = None,
                 request_id: str | None = None) -> dict:
        from services.chat_progress import emit
        emit("queue", "Warte auf Modellzugriff; andere Aufträge können den Aufruf belegen.", spec.name)
        with self._call_lock:
            emit("model", "Modell wird aufgerufen: " + spec.model_name, spec.name)
            supported_tools = tools if "tools" in spec.tags else None
            if spec.provider == "ollama":
                # Erst nach dem gesamten Werkzeug-Loop wird Dolphin geladen;
                # ein Wechsel nach jedem Tool-Schritt wuerde Modelle staendig verdraengen.
                self._letztes_lokales = spec
            try:
                response = self.adapters[spec.provider].call(spec, messages, supported_tools)
            except Exception:
                emit("status", "Modellaufruf fehlgeschlagen; Ausweichroute wird geprüft.", spec.name)
                raise
            reasoning = response.pop("thinking", "") or response.pop("reasoning_content", "")
            if reasoning:
                emit("thinking", str(reasoning), spec.name)
            emit("status", "Modellantwort empfangen.", spec.name)
            usage = response.pop("usage", {}) or {}
            input_tokens, output_tokens = int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))
            uncached = int(usage.get("uncached_input_tokens", input_tokens))
            cached = int(usage.get("cached_input_tokens", 0))
            cache_write = int(usage.get("cache_write_tokens", 0))
            reasoning = int(usage.get("reasoning_tokens", 0))
            multiplier = float(usage.get("cost_multiplier", 1.0))
            cost = ((uncached * spec.cost_input) + (cached * spec.cost_cached_input)
                    + (cache_write * spec.cost_input * 1.25) + (output_tokens * spec.cost_output)) / 1000 * multiplier
            self.budget_used += cost
            self._provider_budgets_zuruecksetzen_falls_noetig()
            self._provider_monthly_used[spec.provider] = self._provider_monthly_used.get(spec.provider, 0.0) + cost
            self._provider_daily_used[spec.provider] = self._provider_daily_used.get(spec.provider, 0.0) + cost
            # Kontextfuellung des letzten Aufrufs: prompt_eval_count ist die
            # exakte Tokenzahl des gesamten Gespraechs, wie es beim Modell ankam.
            if input_tokens:
                self.last_context = {"model": spec.name, "input_tokens": input_tokens,
                                     "context_length": spec.context_length}
            self._usage_repo.insert(
                datetime.now(timezone.utc).isoformat(), spec.provider, spec.model_name, input_tokens, output_tokens,
                cached, cache_write, reasoning, str(usage.get("service_tier", "standard")),
                str(usage.get("tariff", "standard")), multiplier, request_id, cost)
            # Bis 10.09.2026 lief jeder Modellaufruf - bezahlt oder nicht -
            # komplett stumm: der Preis landete nur in model_usage (SQLite),
            # nirgends im Log. Jede Kostenfrage diese Sitzung brauchte eine
            # SQL-Abfrage statt eines Blicks ins Log. Ab jetzt steht jeder
            # Aufruf im Log, mit Preis, egal ob 0 oder nicht - sonst faellt ein
            # teurer Ausreisser erst im naechsten Budget-Check auf, nicht wenn
            # er passiert.
            if cost > 0:
                logger.info("call_llm: %s/%s - %d in / %d out Token, $%.4f (request_id=%s).",
                            spec.provider, spec.model_name, input_tokens, output_tokens, cost, request_id)
            else:
                logger.info("call_llm: %s/%s - %d in / %d out Token, kostenlos (request_id=%s).",
                            spec.provider, spec.model_name, input_tokens, output_tokens, request_id)
            return response

    def call_with_fallback(self, messages: list[dict], tools: list[dict] | None = None,
                           allow_uncensored: bool = False, force_model: str | None = None,
                           strict_tools: bool = False) -> dict:
        # Routing an der eigentlichen Nutzeranfrage ausrichten, nicht an Tool-Ergebnissen –
        # so bleibt eine Aktion über den gesamten Werkzeug-Loop beim passenden Modell.
        # strict_tools kommt von core/agent.py (agent_name != "jude"): ein
        # Sub-Agenten-Dispatch braucht IMMER echte Werkzeuge, unabhaengig davon, wie
        # "plauderhaft" der Auftragstext klingt. Tinos eigener Chat setzt es nicht -
        # er hat immer das volle Toolset geladen, auch fuer reines Plaudern.
        user_messages = [m for m in messages if m.get("role") == "user"]
        prompt = str((user_messages[-1] if user_messages else messages[-1]).get("content", ""))
        complexity, task_type = self.estimate_complexity(prompt), self.task_type(prompt)
        # Sub-Agenten geben ihr Modell fest vor: die Routing-Heuristik waehlte fuer
        # Werkzeugketten das Basismodell, das damit ueberfordert war.
        if force_model and force_model in self.models:
            selected = self.models[force_model]
            # Schutz gegen genau den Fehler, der die Mitarbeiter lahmgelegt hat:
            # ein fest vorgegebenes Modell ohne 'tools' bekam eine Werkzeugkette
            # und schrieb den Aufruf als Fliesstext hin. Wird die Vorgabe hier
            # unbrauchbar, entscheidet wieder die Heuristik.
            requires_tools = strict_tools or (bool(tools) and (
                task_type != "allgemein" or self._is_actionable(prompt)))
            if requires_tools and "tools" not in selected.tags:
                logger.warning("Modell %s kann keine Werkzeuge – Vorgabe verworfen.", force_model)
                selected = self.select_model(prompt, allow_uncensored=allow_uncensored,
                                             needs_tools=True, strict_tools=strict_tools)
        else:
            selected = self.select_model(prompt, allow_uncensored=allow_uncensored, needs_tools=bool(tools),
                                         strict_tools=strict_tools)
        route_id = uuid.uuid4().hex[:16]
        prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()
        self._route_repo.insert(route_id, datetime.now(timezone.utc).isoformat(), task_type, complexity,
                                selected.name, prompt_hash)
        chain = self._resolve_fallbacks(selected, allow_uncensored, needs_tools=bool(tools))
        return self._execute_chain(chain, messages, tools, selected_name=selected.name, route_id=route_id)

    def _execute_chain(self, chain: list[ModelSpec], messages: list[dict], tools: list[dict] | None,
                       *, selected_name: str, route_id: str) -> dict:
        """Arbeitet eine bereits aufgebaute Modellkette ab: ueberspringt gesperrte
        Provider, schneidet den Verlauf pro Modell auf dessen eigenes Fenster zu,
        prueft die Kostenschaetzung, ruft auf, protokolliert jeden Versuch nach
        route_decisions (die Einstiegszeile dafuer legt der Aufrufer bereits an,
        siehe call_with_fallback). Extrahiert aus call_with_fallback, damit ein
        spaeterer registry-basierter Aufrufer (AIRouter) dieselbe Retry-/Logging-/
        Kosten-/Zuschneide-Maschinerie nutzt, statt sie zu duplizieren - nur WIE
        die Kette zustandekommt (Heuristik hier vs. Registry dort) unterscheidet
        sich, die Ausfuehrung ist fuer beide identisch."""
        started = time.monotonic()
        attempts: list[dict] = []
        errors: list[str] = []
        for position, spec in enumerate(chain):
            # Provider kürzlich mit 429 oder einem dauerhaften Fehler (kein
            # Guthaben, gesperrt) gescheitert? Dann gar nicht erst versuchen –
            # 15 Minuten bei 429, bis Mitternacht bei leerem Guthaben. Auf
            # debug, weil die Zeile sonst pro Kettenglied ins Log läuft.
            if _provider_429_gesperrt(spec.provider):
                attempts.append({"model": spec.name, "status": "skipped_provider_gesperrt"})
                logger.debug("Provider %s: Sperre aktiv, Versuch übersprungen.", spec.provider)
                continue
            # Lokales Ollama kuerzlich per Zeitueberschreitung ausgefallen
            # (Server bedient nur eine Anfrage gleichzeitig)? Nur ueberspringen,
            # wenn danach noch etwas anderes in der Kette steht - als letzte
            # Stufe wird IMMER versucht, egal wie kuerzlich es scheiterte: ein
            # voruebergehend ausgelastetes Modell ist die letzte Chance auf
            # Erfolg, kein dauerhaft totes wie ein leeres Guthaben (12.09.2026,
            # siehe Klassenkommentar bei OllamaAdapter.kuerzlich_ausgefallen()).
            if (position < len(chain) - 1 and spec.provider == "ollama"
                    and self.adapters["ollama"].kuerzlich_ausgefallen()):
                attempts.append({"model": spec.name, "status": "skipped_kuehlzeit"})
                logger.debug("Lokales Ollama: kuerzlich ausgefallen, Versuch uebersprungen "
                            "(noch ein weiteres Modell in der Kette).")
                continue
            # Erst zuschneiden, dann rechnen und rufen: die Kostenschaetzung
            # muss sich auf das beziehen, was wirklich rausgeht, sonst lehnt das
            # Budget einen Versuch wegen Token ab, die gar nicht gesendet werden.
            nachrichten = self._zuschneiden(messages, spec)
            if not self._provider_affordable(spec, nachrichten):
                attempts.append({"model": spec.name, "status": "skipped_cost_limit"})
                continue
            try:
                attempt_started = time.monotonic()
                response = self.call_llm(spec, nachrichten, tools, request_id=route_id)
                # Eine erfolgreiche Antwort wird angenommen, ohne sie von einem
                # zweiten Modell nachbewerten zu lassen (entfernt 05.09.2026):
                # eine "inadequate"-Note eskalierte zur naechsten Kettenstufe,
                # aber wenn davon nur noch gesperrte Provider oder ein schwaecheres
                # lokales Modell uebrig waren, endete das zuverlaessig in einem
                # kompletten Fehlschlag statt in der bereits vorliegenden, echten
                # Antwort - gemessen am ROI-Guide-Lauf 05.09.2026: gpt-5.6-terra
                # antwortete brauchbar, wurde als "inadequate" verworfen, danach
                # scheiterten zwei gesperrte Claude-Stufen und ein 45s-Timeout auf
                # lokal qwen3, obwohl das schon rejizierte Ergebnis vorlag.
                attempts.append({"model": spec.name, "status": "ok",
                                 "latency_ms": int((time.monotonic() - attempt_started) * 1000)})
                # Erfolg: Provider freigeben (nicht mehr als gesperrt merken).
                _provider_429_merken(spec.provider, False)
                response["_model"] = spec.name
                response["_route_id"] = route_id
                self._route_repo.mark_success(route_id, spec.name, int(spec.name != selected_name),
                                              int((time.monotonic() - started) * 1000), json.dumps(attempts))
                return response
            except Exception as exc:
                # War es eine 429-Antwort oder ein dauerhafter Fehler (kein
                # Guthaben, Account gesperrt)? Dann merken und überspringen –
                # bei einem dauerhaften Fehler sofort, ohne zweiten Versuch.
                dauerhaft = _ist_dauerhafter_fehler(exc)
                war_429 = dauerhaft or "429" in str(exc)
                _provider_429_merken(spec.provider, war_429, sofort=dauerhaft)
                errors.append(f"{spec.name}: {exc}")
                attempts.append({"model": spec.name, "status": "error", "error": str(exc)[:500]})
                logger.warning("Modell %s fehlgeschlagen: %s", spec.name, exc)
        self._route_repo.mark_failure(route_id, int((time.monotonic() - started) * 1000),
                                      json.dumps(attempts), " | ".join(errors))
        raise RuntimeError("Alle Modellaufrufe fehlgeschlagen: " + " | ".join(errors))

    def feedback(self, route_id: str, value: int) -> dict:
        if value not in {-1, 1}:
            raise ValueError("Feedback muss -1 oder 1 sein.")
        self._route_repo.record_feedback(route_id, value, datetime.now(timezone.utc).isoformat())
        row = self._route_repo.get(route_id)
        if not row:
            raise KeyError("Routing-Entscheidung nicht gefunden.")
        return row

    def context_budget(self) -> int:
        """Groesstes verfuegbares Kontextfenster – der Verlauf wird erst beim
        einzelnen Modell zugeschnitten (``_zuschneiden``), nicht vorher.

        Vorher stand hier das KLEINSTE Fenster der lokalen Modelle. Das war
        richtig, solange alles lokal lief, und wurde falsch, als die Kette in
        die Cloud ging: gemessen 04.09.2026 arbeitete jeder Mitarbeiterlauf mit
        8192 * 0,75 = 6144 Token Verlauf, auch auf cloud_openai_terra mit einem
        Fenster von 1.050.000 – 0,6 % davon. Der Auftrag ist die aelteste
        Nicht-System-Nachricht und flog dadurch als Erstes heraus; danach
        reagierte der Agent nur noch auf die letzte Werkzeugquittung. Sichtbare
        Folgen an einem Tag: 38x ``report_to_tino`` hintereinander im selben
        Lauf, 38x dieselbe Datei gelesen, 6,00 Mio. Eingabe- gegen 121k
        Ausgabe-Token.
        """
        fenster = [spec.context_length for spec in self.models.values()]
        return max(fenster) if fenster else 16384

    @staticmethod
    def _nachrichtenkosten(message: dict) -> int:
        """Grobe Tokenschaetzung einer Nachricht (~3,6 Zeichen je Token im
        Deutschen). Spiegelt bewusst die Schaetzung in ``Agent._trim_history``;
        beide muessen dieselbe Groessenordnung liefern, sonst schneidet mal die
        eine, mal die andere Seite."""
        content = message.get("content")
        if isinstance(content, dict) and "_bildbloecke" in content:
            return 1800                      # ein Bild kostet ~1,5k Token
        text = (content if isinstance(content, str)
                else json.dumps(content, ensure_ascii=False) if content else "")
        return int(len(text) / 3.6) + 8

    def _zuschneiden(self, messages: list[dict], spec: ModelSpec) -> list[dict]:
        """Verlauf auf das Fenster GENAU DIESES Modells kuerzen.

        Die Kette reicht von 8k (lokal) bis 1.050.000 (cloud_openai_terra).
        Einmal vorab auf das kleinste Fenster zu kuerzen verschenkt bei jedem
        groesseren Modell den Kontext; gar nicht zu kuerzen sprengt das
        kleinste. Deshalb hier, pro Versuch, gegen das tatsaechliche Fenster.
        25 % bleiben fuer Antwort und Werkzeugdefinitionen frei.
        """
        if not messages:
            return messages
        budget = int(spec.context_length * 0.75)
        system, rest = messages[0], messages[1:]
        gesamt = self._nachrichtenkosten(system)
        behalten: list[dict] = []
        for message in reversed(rest):
            gesamt += self._nachrichtenkosten(message)
            if gesamt > budget and behalten:
                break
            behalten.append(message)
        behalten.reverse()
        # Ein Werkzeug-Ergebnis ohne den zugehoerigen Aufruf verwirrt die Modelle.
        while behalten and behalten[0].get("role") == "tool":
            behalten.pop(0)
        if len(behalten) == len(rest):
            return messages                  # nichts gekuerzt, Original weitergeben
        logger.debug("Verlauf fuer %s auf %d von %d Nachrichten gekuerzt (Fenster %d).",
                     spec.name, len(behalten) + 1, len(messages), spec.context_length)
        return [system, *behalten]

    def status(self) -> dict[str, Any]:
        month = datetime.now(timezone.utc).strftime("%Y-%m")
        totals = self._usage_repo.monthly_usage_summary(month)
        decisions = self._route_repo.monthly_summary(month)
        recent = self._route_repo.recent(25)
        by_model = self._usage_repo.by_model_monthly(month)
        return {
            "paid_models_enabled": self.paid_models_enabled,
            "budget_used_usd": round(self.budget_used, 6),
            "budget_limit_usd": self.budget_limit,
            "request_cost_limit_usd": self.request_cost_limit,
            "month": month,
            "usage": dict(totals),
            "context": self.last_context,
            "routing_training": dict(decisions),
            "usage_by_model": [dict(row) for row in by_model],
            "recent_routes": [dict(row) for row in recent],
            "models": [{
                "name": model.name,
                "provider": model.provider,
                "model_name": model.model_name,
                "enabled": self._provider_enabled(model.provider),
                "local": model.provider == "ollama",
                "tags": model.tags,
            } for model in self.models.values()],
        }
