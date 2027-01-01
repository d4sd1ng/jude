"""Lokales Wake-Word, sprachaktivitätsgesteuerte Aufnahme und Whisper-STT."""

from __future__ import annotations

import os
import re
import time
from collections import deque
from functools import lru_cache

import logging

import numpy as np

from speech.wakeword import JudeWakeWordModel

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16_000
WAKE_BLOCK = 1_280  # 80 ms, Vorgabe des Wake-Word-Modells


@lru_cache(maxsize=1)
def _model():
    from faster_whisper import WhisperModel
    from core.paths import MODELS_DIR
    # whisper-base ist auf CPU deutlich schneller als -small und für die kurzen
    # deutschen Sprachbefehle ausreichend genau; per WHISPER_MODEL übersteuerbar.
    default_dir = MODELS_DIR / "whisper-base"
    if not (default_dir / "model.bin").is_file():
        default_dir = MODELS_DIR / "whisper-small"
    default = str(default_dir)
    configured = os.getenv("WHISPER_MODEL", default)
    if configured == default and not os.path.isfile(os.path.join(default, "model.bin")):
        raise RuntimeError("Lokales Whisper-Modell fehlt oder ist unvollständig: " + default)
    return WhisperModel(configured, device=os.getenv("WHISPER_DEVICE", "cpu"), compute_type="int8")


def normalize(audio: np.ndarray, target_peak: float = 0.5) -> np.ndarray:
    """Hebt eine Aufnahme auf einen brauchbaren Pegel.

    Tinos Mikrofon steuert nur ~6 % aus. Whispers vorgeschaltete
    Sprachaktivitätserkennung (Silero) verwirft so leises Material vollständig
    als Stille – die Transkription lieferte durchgehend leeren Text, und das
    Aktivierungswort wurde nur aus nächster Nähe erkannt. Reines Rauschen wird
    nicht hochgezogen (Untergrenze), damit die Stille auch Stille bleibt.
    """
    peak = float(np.abs(audio).max()) if len(audio) else 0.0
    if peak < 40:                      # praktisch Stille: nicht verstärken
        return audio.astype(np.float32) / 32768.0
    scaled = audio.astype(np.float32) / peak * target_peak
    return np.clip(scaled, -1.0, 1.0)


def transcribe(audio: np.ndarray, use_vad: bool = True) -> str:
    segments, _ = _model().transcribe(normalize(audio),
                                      language=os.getenv("WHISPER_LANGUAGE") or "de",
                                      vad_filter=use_vad, beam_size=1,
                                      condition_on_previous_text=False)
    return " ".join(segment.text.strip() for segment in segments).strip()


def listen(seconds: float = 5.0, sample_rate: int = SAMPLE_RATE) -> str:
    """Kompatibler fester Aufnahmeweg ohne Wake-Word."""
    try:
        import sounddevice as sd
    except ImportError as exc:
        raise RuntimeError("Sprachmodus benötigt faster-whisper, numpy und sounddevice.") from exc
    audio = sd.rec(int(seconds * sample_rate), samplerate=sample_rate, channels=1, dtype="int16")
    sd.wait()
    return transcribe(np.ravel(audio))


_WHISPER_JUNK = re.compile(r"copyright|untertitel|\bzdf\b|\bwdr\b|\bswr\b|\bard\b")


class PhraseWakeListener:
    """Aktivierungswort über Whisper statt über ein trainiertes Modell.

    Das selbst trainierte ONNX-Modell verlangte eine nahezu identische
    Aussprache (Schwelle 0,99 = niedrigster Score der Trainingsaufnahmen) und
    versagte schon ab einem halben Meter Abstand. Erkannt wird deshalb rein
    über den transkribierten Text – jede Phrase funktioniert sofort, ohne
    Training, und lässt sich in der GUI ändern.

    Die Aufnahme läuft über einen Callback kontinuierlich in einen Ringpuffer;
    die (langsame) Transkription liest nur Schnappschüsse daraus. Vorher
    blockierte das Transkribieren das Einlesen, der Treiberpuffer lief über
    und die Phrase wurde zerstückelt – kurze Wörter kamen durch, das
    Aktivierungswort nie. Der Abgleich ist unscharf (difflib) und prüft auch
    das vorige Fenster mit, damit eine an der Fenstergrenze zerteilte Phrase
    trotzdem zündet.
    """

    def __init__(self, phrase: str | None = None, window: float = 4.0, hop: float = 1.0):
        self.phrase = _spoken_phrase(phrase or os.getenv("JUDE_WAKE_PHRASE", "Jude angetreten"))
        self.window = max(1.5, float(os.getenv("JUDE_WAKE_WINDOW", window)))
        self.hop = max(0.4, float(os.getenv("JUDE_WAKE_HOP", hop)))
        self._stream = None
        self._chunks: deque[bytes] | None = None
        self._last_heard = ""

    def _open(self):
        import sounddevice as sd
        if self._stream is None:
            self._chunks = deque(maxlen=max(2, int(self.window / 0.1)))

            def _capture(indata, frames, time_info, status):
                self._chunks.append(bytes(indata))

            self._stream = sd.RawInputStream(samplerate=SAMPLE_RATE, channels=1,
                                             dtype="int16", blocksize=int(0.1 * SAMPLE_RATE),
                                             callback=_capture)
            self._stream.start()
        return self._stream

    def _matches(self, heard: str) -> bool:
        import difflib
        needed = len(self.phrase.split())
        for text in (heard, (self._last_heard + " " + heard).strip()):
            if self.phrase in text:
                return True
            words = text.split()
            for i in range(max(1, len(words) - needed + 1)):
                candidate = " ".join(words[i:i + needed])
                if difflib.SequenceMatcher(None, self.phrase, candidate).ratio() >= 0.75:
                    return True
        return False

    def wait(self, timeout: float | None = None, should_stop=None) -> float:
        self._open()
        started = time.monotonic()
        while timeout is None or time.monotonic() - started < timeout:
            if should_stop and should_stop():
                raise TimeoutError("Aufnahme unterbrochen.")
            time.sleep(0.25)
            chunks = list(self._chunks or ())
            if len(chunks) < (self._chunks.maxlen or 2) // 2:
                continue
            audio = np.frombuffer(b"".join(chunks), dtype=np.int16)
            if float(np.abs(audio).max()) < 40:  # Stille: Whisper würde nur halluzinieren
                continue
            heard = _spoken_phrase(transcribe(audio, use_vad=False))
            if heard and self._matches(heard):
                self._chunks.clear()
                self._last_heard = ""
                return 1.0
            if heard and heard != self._last_heard and not _WHISPER_JUNK.search(heard):
                logger.info("gehört: %r (warte auf %r)", heard, self.phrase)
            self._last_heard = heard
        raise TimeoutError("Aktivierungswort nicht erkannt.")

    def close(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None
            self._chunks = None


class OnnxWakeWordListener:
    def __init__(self, threshold: float | None = None):
        try:
            from pyopen_wakeword import OpenWakeWordFeatures
        except ImportError as exc:
            raise RuntimeError("Wake-Word-Modus benötigt pyopen-wakeword.") from exc
        self.detector = JudeWakeWordModel()
        self.features = OpenWakeWordFeatures.from_builtin()
        self.threshold = threshold if threshold is not None else self.detector.threshold
        self.trigger_frames = max(1, int(os.getenv("WAKE_WORD_TRIGGER_FRAMES", "2")))

    def wait(self, timeout: float | None = None, should_stop=None) -> float:
        import sounddevice as sd
        started, consecutive, peak = time.monotonic(), 0, 0.0
        features_ready = False
        recent_audio: deque[bytes] = deque(maxlen=int(4.0 * SAMPLE_RATE / WAKE_BLOCK))
        expected = _spoken_phrase(os.getenv("JUDE_WAKE_PHRASE", "Jude angetreten"))
        self.detector.reset()
        self.features.reset()
        with sd.RawInputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=WAKE_BLOCK) as stream:
            while timeout is None or time.monotonic() - started < timeout:
                if should_stop and should_stop():
                    raise TimeoutError("Aufnahme unterbrochen.")
                block, overflowed = stream.read(WAKE_BLOCK)
                if overflowed:
                    continue
                recent_audio.append(bytes(block))
                generated = list(self.features.process_streaming(bytes(block)))
                if not features_ready:
                    # reset() erzeugt zunächst den internen Null-Autofill.
                    features_ready = True
                    continue
                for features in generated:
                    for probability in self.detector.process_streaming(features):
                        peak = max(peak, float(probability))
                        consecutive = consecutive + 1 if probability >= self.threshold else 0
                        if consecutive >= self.trigger_frames:
                            # Der Klassifikator ist nur der stromsparende Vorfilter. Whisper
                            # bestätigt lokal die vollständige seltene Phrase, bevor Jude aufwacht.
                            heard = _spoken_phrase(transcribe(np.frombuffer(b"".join(recent_audio), dtype=np.int16)))
                            if expected in heard:
                                return peak
                            # Der Klassifikator hat angeschlagen, Whisper widerspricht:
                            # ohne diese Meldung bleibt das Aufwachen unerklaerlich stumm.
                            logger.warning("Wake-Word verworfen (Score %.3f): Whisper verstand %r statt %r",
                                           peak, heard or "<nichts>", expected)
                            consecutive, peak = 0, 0.0
                            self.detector.reset()
        raise TimeoutError("Aktivierungswort nicht erkannt.")

    def close(self) -> None:
        self.detector.close()
        self.features.close()


def WakeWordListener(*args, **kwargs):
    """Wählt die Erkennung: standardmäßig Whisper (jede Phrase, kein Training),
    per ``JUDE_WAKE_ENGINE=onnx`` das alte trainierte Modell."""
    if os.getenv("JUDE_WAKE_ENGINE", "whisper").strip().lower() == "onnx":
        return OnnxWakeWordListener(*args, **kwargs)
    return PhraseWakeListener()


def _ready_tone() -> None:
    """Kurzer lokaler Ton bestätigt die Aktivierung; Fehler verhindern keine Aufnahme."""
    try:
        import sounddevice as sd
        samples = np.arange(int(SAMPLE_RATE * 0.09))
        tone = (0.12 * np.sin(2 * np.pi * 880 * samples / SAMPLE_RATE)).astype(np.float32)
        sd.play(tone, SAMPLE_RATE, blocking=True)
    except Exception:
        print("\a", end="", flush=True)


def _spoken_phrase(value: str) -> str:
    return " ".join(re.findall(r"[\wäöüß]+", value.casefold(), flags=re.UNICODE))


def record_until_silence(max_seconds: float = 12.0, start_timeout: float = 5.0,
                         silence_seconds: float = 0.9, should_stop=None) -> np.ndarray:
    import sounddevice as sd
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    blocksize = 800  # 50 ms
    recent = deque(maxlen=40)
    blocks = []
    samples_seen = 0
    speech_start = None
    last_speech_end = None
    started = time.monotonic()
    options = VadOptions(min_speech_duration_ms=100,
                         min_silence_duration_ms=round(silence_seconds * 1000),
                         speech_pad_ms=0)
    with sd.RawInputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=blocksize) as stream:
        while True:
            if should_stop and should_stop():
                return np.empty(0, dtype=np.int16)
            if speech_start is None and time.monotonic() - started >= start_timeout:
                raise TimeoutError("Nach der Aktivierung wurde kein Befehl erkannt.")
            raw, overflowed = stream.read(blocksize)
            if overflowed:
                raise RuntimeError("Mikrofonaufnahme übergelaufen; Sprachbefehl bitte wiederholen.")
            block = np.frombuffer(raw, dtype=np.int16).copy()
            recent.append(block)
            samples_seen += len(block)
            if speech_start is not None:
                blocks.append(block)
            if samples_seen % (5 * blocksize):
                continue
            window = np.concatenate(recent)
            # The former 400 ms calibration swallowed early words and could set
            # its RMS gate above the entire command. Detect normalized speech,
            # retaining the lead-in, instead of comparing mic volume to itself.
            segments = get_speech_timestamps(normalize(window), options)
            if segments:
                if speech_start is None:
                    speech_start = samples_seen - len(window) + segments[0]["start"]
                    blocks = list(recent)
                last_speech_end = samples_seen - len(window) + segments[-1]["end"]
            if speech_start is not None:
                if samples_seen - last_speech_end >= silence_seconds * SAMPLE_RATE:
                    break
                if samples_seen - speech_start >= max_seconds * SAMPLE_RATE:
                    break
    return np.concatenate(blocks)


def listen_after_wake_word(listener: WakeWordListener, max_command_seconds: float = 12.0) -> tuple[str, float]:
    confidence = listener.wait()
    _ready_tone()
    command = transcribe(record_until_silence(max_seconds=max_command_seconds))
    if not command:
        raise RuntimeError("Whisper konnte keinen Sprachbefehl transkribieren.")
    return command, confidence


def listen_active_command(max_command_seconds: float = 12.0, start_timeout: float = 30.0) -> str:
    """Nimmt im dauerhaft aktiven Zustand den nächsten Befehl ohne neues Wake Word auf."""
    command = transcribe(record_until_silence(max_seconds=max_command_seconds,
                                              start_timeout=start_timeout))
    if not command:
        raise RuntimeError("Whisper konnte keinen Sprachbefehl transkribieren.")
    return command
