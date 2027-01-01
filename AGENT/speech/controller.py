"""Hintergrund-Sprachsteuerung für GUI- und Desktop-Betrieb.

Kapselt den Wake-Word→Befehl→Antwort-Kreislauf aus dem CLI-Sprachmodus als
stoppbaren Thread, damit Web-GUI und Desktop-Fenster dieselbe Sprachsteuerung
nutzen können. Ereignisse (gehörte Befehle, Antworten, Zustandswechsel) werden
in einem Ringpuffer gesammelt, den die GUI per Polling abholt.
"""

from __future__ import annotations

import concurrent.futures
import itertools
import logging
import os
import threading
import time
from collections import deque

logger = logging.getLogger(__name__)


import re

def _phrase(value: str) -> str:
    from speech.stt import _spoken_phrase
    return _spoken_phrase(value)


_FEEDBACK_POSITIVE = re.compile(
    r"\b(das war (sehr )?gut|gut gemacht|perfekt|passt( genau)?|sehr gut|richtig gut|"
    r"das war (richtig|hilfreich|super|klasse|top)|top|danke das (war|hat) geholfen)\b",
    re.IGNORECASE,
)
_FEEDBACK_NEGATIVE = re.compile(
    r"\b(das war (schlecht|falsch|nicht gut|unbrauchbar|mist|daneben|nutzlos)|"
    r"unzureichend|das stimmt (so )?nicht|das war (kompletter )?quatsch)\b",
    re.IGNORECASE,
)


class VoiceController:
    """Steuert genau einen Sprach-Thread; alle öffentlichen Methoden sind threadsicher."""

    def __init__(self, agent, agent_lock: threading.Lock,
                 wake_word: str | None = None, sleep_word: str | None = None,
                 record_seconds: float = 12.0, briefing=None):
        self.agent = agent
        self.agent_lock = agent_lock
        self.briefing = briefing
        self.briefing_enabled = os.getenv("JUDE_BRIEFING", "true").strip().lower() in {
            "1", "true", "an", "on", "ja"}
        self.wake_word = wake_word or os.getenv("JUDE_WAKE_PHRASE", "Jude angetreten")
        self.sleep_word = sleep_word or os.getenv("JUDE_SLEEP_PHRASE", "Jude Zapfenstreich")
        self.record_seconds = max(6.0, float(record_seconds))
        user_name = os.getenv("JUDE_USER_NAME", "Tino").strip()
        # Passend zu Weck- und Schlafwort ("angetreten" / "Zapfenstreich"):
        # knappe Meldung statt Small Talk. Beides in der GUI überschreibbar.
        self.greeting = os.getenv("JUDE_GREETING", "Zu Befehl.")
        self.farewell = os.getenv("JUDE_FAREWELL", "Zapfenstreich.")
        self._events: deque[dict] = deque(maxlen=200)
        self._ids = itertools.count(1)
        self._state = "aus"
        self._error: str | None = None
        self._stop = threading.Event()
        self._skip = threading.Event()        # aktuellen Abschnitt überspringen
        self._skip_all = threading.Event()    # restliches Briefing überspringen
        self._thread: threading.Thread | None = None
        self._guard = threading.Lock()
        self._tts_warned = False
        self._generation = 0
        self._closed = False
        self._playback_lock = threading.Lock()
        self._microphone_lock = threading.Lock()
        self._speaking = threading.Event()
        # Einzelner Worker statt direktem Thread pro Aufruf: mehrere schnell
        # aufeinanderfolgende Chat-Antworten sollen nacheinander gesprochen
        # werden, nicht gleichzeitig über sd.play() ins Gehege kommen.
        self._speak_executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="jude-speak")
        from core.paths import DATA_DIR
        self._brief_state_path = DATA_DIR / "voice_briefing.json"

    # ------------------------------------------------------------------ API

    def start(self, wachwort_pflicht: bool = True) -> dict:
        """``wachwort_pflicht=False``: manuell per Knopf gestartet – der Klick

        IST die Aktivierung, ein zusätzliches Wachwort macht den Knopf sinnlos.
        Beim automatischen Start (Login, kein bewusster Klick im Moment) bleibt
        das Wachwort Pflicht – sonst hört Jude ab dem Hochfahren dauerhaft ohne
        jede Aktivierungsgeste mit."""
        with self._guard:
            if self._closed:
                raise RuntimeError("Sprachsteuerung wurde endgültig beendet.")
            if self._thread and self._thread.is_alive():
                return self.status()
            self._stop.clear()
            self._skip.clear()
            self._skip_all.clear()
            self._error = None
            self._wachwort_pflicht = wachwort_pflicht
            self._thread = threading.Thread(target=self._run, name="jude-voice", daemon=True)
            self._thread.start()
        return self.status()

    def stop(self) -> dict:
        with self._guard:
            thread = self._thread
            self._stop.set()
        self.interrupt()
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        self._set_state("aus")
        return self.status()

    def set_phrases(self, wake_word: str | None = None, sleep_word: str | None = None,
                    greeting: str | None = None, farewell: str | None = None) -> dict:
        """Aktivierungs- und Schlafwort zur Laufzeit ändern (GUI-Feld).

        Mit der Whisper-Erkennung genügt der reine Text – kein Training nötig.
        Der Sprach-Thread wird neu gestartet, damit er die neue Phrase hört.
        """
        if wake_word and wake_word.strip():
            self.wake_word = wake_word.strip()
            os.environ["JUDE_WAKE_PHRASE"] = self.wake_word
        if sleep_word and sleep_word.strip():
            self.sleep_word = sleep_word.strip()
            os.environ["JUDE_SLEEP_PHRASE"] = self.sleep_word
        if greeting is not None and greeting.strip():
            self.greeting = greeting.strip()
            os.environ["JUDE_GREETING"] = self.greeting
        if farewell is not None and farewell.strip():
            self.farewell = farewell.strip()
            os.environ["JUDE_FAREWELL"] = self.farewell
        if self._thread and self._thread.is_alive():
            self.stop()
            self.start()
        return self.status()

    def status(self) -> dict:
        return {
            "running": bool(self._thread and self._thread.is_alive()),
            "state": self._state,
            "wake_word": self.wake_word,
            "sleep_word": self.sleep_word,
            "greeting": self.greeting,
            "farewell": self.farewell,
            "error": self._error,
        }

    def events(self, since: int = 0) -> dict:
        items = [e for e in self._events if e["id"] > since]
        last_id = items[-1]["id"] if items else since
        return {"events": items, "last_id": last_id, **self.status()}

    def generation(self) -> int:
        with self._guard:
            return self._generation

    def interrupt(self) -> dict:
        """Stoppt Ausgabe und verwirft wartende sowie noch entstehende Antworten."""
        with self._guard:
            self._generation += 1
            self._skip_all.set()
            self._skip.set()
        try:
            import sounddevice as sd
            sd.stop()
        except Exception:
            pass
        self._emit("state", "Sprachausgabe gestoppt")
        return self.status()

    def handle_command(self, text: str) -> bool:
        phrase = _phrase(text)
        sleep = phrase == _phrase(self.sleep_word)
        if phrase.startswith("jude "):
            phrase = phrase[5:]
        if not sleep and phrase not in {
            "stop", "stopp", "ruhe", "sei still", "sei bitte still", "bitte sei still",
            "hör auf", "hoer auf", "hör auf zu reden", "hoer auf zu reden",
            "bitte stopp", "bitte stop", "sprachausgabe stoppen", "nicht weiterreden",
        }:
            return False
        self._emit("heard", text)
        if sleep:
            self._stop.set()
        self.interrupt()
        return True

    def shutdown(self) -> None:
        with self._guard:
            self._closed = True
        self.stop()
        self._speak_executor.shutdown(wait=True, cancel_futures=True)

    def speak_answer(self, text: str, generation: int | None = None) -> None:
        if not text or not (self._thread and self._thread.is_alive()):
            return
        with self._guard:
            if self._closed or self._stop.is_set():
                return
            token = self._generation if generation is None else generation
            if token != self._generation:
                return
            self._speak_executor.submit(self._speak, text, True, token)

    def skip(self) -> dict:
        """Überspringt den gerade gesprochenen Abschnitt und geht zum nächsten Thema."""
        self._skip.set()
        return self.status()

    def skip_all(self) -> dict:
        """Bricht das restliche Briefing ab."""
        return self.interrupt()

    # ------------------------------------------------------------ intern

    def _emit(self, kind: str, text: str, **extra) -> None:
        self._events.append({"id": next(self._ids), "kind": kind, "text": text,
                             "ts": time.time(), **extra})

    def _set_state(self, state: str) -> None:
        if state != self._state:
            self._state = state
            self._emit("state", state)

    def _listen_for_interrupt(self, finished: threading.Event) -> None:
        from speech.stt import record_until_silence, transcribe
        try:
            with self._microphone_lock:
                while not finished.is_set() and not self._stop.is_set():
                    try:
                        audio = record_until_silence(max_seconds=2.5, start_timeout=0.4,
                                                     silence_seconds=0.25,
                                                     should_stop=finished.is_set)
                    except TimeoutError:
                        continue
                    if finished.is_set() or self._stop.is_set():
                        break
                    if len(audio):
                        text = transcribe(audio)
                        if finished.is_set() or self._stop.is_set():
                            break
                        if self.handle_command(text):
                            break
        except Exception as exc:
            logger.warning("Sprachabbruch konnte nicht lauschen: %s", exc)
            self._emit("warning", "Sprachabbruch nicht verfügbar; bitte Stopptaste verwenden.")

    def _speak(self, text: str, interruptible: bool = False, generation: int | None = None) -> None:
        from speech.tts import speak
        token = self.generation() if generation is None else generation
        with self._playback_lock:
            if self._stop.is_set() or token != self.generation():
                return
            # Alle Ausgaben einschließlich Begrüßung und Rückmeldungen sind stoppbar.
            self._skip.clear()
            finished = threading.Event()
            self._speaking.set()
            monitor = threading.Thread(target=self._listen_for_interrupt, args=(finished,),
                                       name="jude-speech-interrupt", daemon=True)
            monitor.start()
            try:
                speak(text, should_stop=lambda: self._skip.is_set() or self._stop.is_set()
                      or token != self.generation())
            except Exception as exc:
                if not self._tts_warned:
                    self._tts_warned = True
                    self._emit("warning", f"Sprachausgabe nicht verfügbar: {exc}")
                logger.warning("Sprachausgabe fehlgeschlagen: %s", exc)
            finally:
                finished.set()
                monitor.join(timeout=2.0)
                self._speaking.clear()

    # -- Einmal-täglich-Zustand des vollständigen Briefings -----------------

    def _today(self) -> str:
        from datetime import datetime
        return datetime.now().strftime("%Y-%m-%d")

    def _full_brief_done_today(self) -> bool:
        import json
        try:
            state = json.loads(self._brief_state_path.read_text(encoding="utf-8"))
            return state.get("last_full_brief") == self._today()
        except Exception:
            return False

    def _mark_full_brief(self) -> None:
        import json
        try:
            self._brief_state_path.parent.mkdir(parents=True, exist_ok=True)
            self._brief_state_path.write_text(json.dumps({"last_full_brief": self._today()}), encoding="utf-8")
        except Exception as exc:
            logger.warning("Briefing-Zustand nicht speicherbar: %s", exc)

    def _speak_briefing(self, generation: int | None = None) -> None:
        token = self.generation() if generation is None else generation
        if not self.briefing_enabled or token != self.generation() or self._stop.is_set():
            return
        full = not self._full_brief_done_today()
        try:
            if self.briefing is None:
                from services.briefing import BriefingService
                self.briefing = BriefingService()
            segments = self.briefing.segments(full=full)
        except Exception as exc:
            self._emit("warning", f"Briefing nicht verfügbar: {exc}")
            return
        if not segments:
            return
        self._skip.clear()
        self._skip_all.clear()
        for segment in segments:
            if self._stop.is_set() or self._skip_all.is_set() or token != self.generation():
                break
            self._skip.clear()
            self._emit("answer", segment["text"], kind_detail="briefing", topic=segment.get("topic"))
            self._set_state("spricht")
            self._speak(segment["text"], interruptible=True, generation=token)
        self._skip.clear()
        self._skip_all.clear()
        if full:
            self._mark_full_brief()

    def _maybe_feedback(self, text: str) -> bool:
        """Erkennt gesprochenes Lob/Kritik und bewertet die letzte Routing-Entscheidung."""
        positive = bool(_FEEDBACK_POSITIVE.search(text))
        negative = bool(_FEEDBACK_NEGATIVE.search(text))
        if not (positive or negative) or (positive and negative):
            return False
        route_id = getattr(self.agent, "last_route_id", None)
        self._emit("heard", text)
        if not route_id:
            self._speak("Dazu gibt es noch keine Antwort zum Bewerten.")
            return True
        value = 1 if positive else -1
        try:
            self.agent.router.feedback(route_id, value)
        except Exception as exc:
            logger.warning("Sprach-Feedback fehlgeschlagen: %s", exc)
            self._speak("Das Feedback konnte ich nicht speichern.")
            return True
        ack = "Danke, ich habe es als gut vermerkt." if positive else "Verstanden, ich vermerke es als unzureichend."
        self._emit("answer", ack, feedback=value, route_id=route_id)
        self._speak(ack)
        return True

    def _respond(self, text: str) -> None:
        if self.handle_command(text):
            return
        token = self.generation()
        self._set_state("denkt")
        self._emit("heard", text)
        with self.agent_lock:
            answer = self.agent.process_input(text)
        self._emit("answer", answer, model=self.agent.last_model)
        self._set_state("spricht")
        # Auch normale Antworten müssen abbrechbar sein (Ansage Tino) – vorher
        # ließ sich nur das Briefing überspringen, lange Antworten liefen durch.
        self._skip.clear()
        self._speak(answer, interruptible=True, generation=token)
        self._skip.clear()

    def _run(self) -> None:
        from speech.stt import (
            WakeWordListener,
            _ready_tone,
            record_until_silence,
            transcribe,
        )
        pflicht = getattr(self, "_wachwort_pflicht", True)
        listener = None
        if pflicht:
            try:
                listener = WakeWordListener()
            except Exception as exc:
                self._error = str(exc)
                self._emit("error", f"Sprachsteuerung konnte nicht starten: {exc}")
                self._set_state("fehler")
                return
        erstlauf = True
        try:
            while not self._stop.is_set():
                if self._speaking.is_set():
                    self._stop.wait(0.05)
                    continue
                if pflicht:
                    self._set_state("wartet")
                    try:
                        # Begrenzte Wartefenster halten den Thread stoppbar; lang genug,
                        # damit die Erkennungspuffer nicht mitten in der Phrase zurückgesetzt werden.
                        with self._microphone_lock:
                            try:
                                listener.wait(timeout=10.0, should_stop=lambda:
                                              self._stop.is_set() or self._speaking.is_set())
                            finally:
                                listener.close()
                    except TimeoutError:
                        continue
                    except Exception as exc:
                        self._error = str(exc)
                        self._emit("error", f"Wake-Word-Fehler: {exc}")
                        self._set_state("fehler")
                        return
                    if self._stop.is_set():
                        break
                    _ready_tone()
                if pflicht or erstlauf:
                    # Freundliche Begrüßung beim Aufwachen statt das Wake-Wort als Befehl zu
                    # deuten. Ohne Wachwort-Pflicht nur einmal beim Start, sonst wiederholt sich
                    # die Begrüßung samt Briefing nach jeder stillen Pause.
                    token = self.generation()
                    self._emit("answer", self.greeting)
                    self._set_state("spricht")
                    self._speak(self.greeting, generation=token)
                    self._speak_briefing(generation=token)
                    erstlauf = False
                # Dauerhaft aktiver Zustand bis Schlafwort oder Stille (mit Wachwort-Pflicht)
                # bzw. auf Dauer ohne (der Knopf-Klick war die Aktivierung).
                while not self._stop.is_set():
                    if self._speaking.is_set():
                        self._stop.wait(0.05)
                        continue
                    self._set_state("aktiv")
                    try:
                        with self._microphone_lock:
                            audio = record_until_silence(max_seconds=self.record_seconds,
                                start_timeout=30.0, should_stop=lambda:
                                self._stop.is_set() or self._speaking.is_set())
                        if self._stop.is_set():
                            break
                        if not len(audio) or self._speaking.is_set():
                            continue
                        text = transcribe(audio)
                    except TimeoutError:
                        self._emit("state", "schläft nach Stille")
                        break
                    except Exception as exc:
                        self._error = str(exc)
                        self._emit("error", f"Sprachbefehl konnte nicht aufgenommen werden: {exc}")
                        self._set_state("fehler")
                        return
                    if not text:
                        continue
                    if self.handle_command(text):
                        continue
                    if self._maybe_feedback(text):
                        continue
                    self._respond(text)
        finally:
            if listener is not None:
                listener.close()
            if self._error is None:
                self._set_state("aus")
