import subprocess
import threading
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from speech import stt


@pytest.fixture(scope='module')
def quiet_speech():
    from speech.tts import _default_model, _model_sample_rate, _piper_binary, _resample
    model, binary = _default_model(), _piper_binary()
    if not model or not binary:
        pytest.skip('Local Piper voice required for real speech fixture')
    result = subprocess.run([binary, '--model', model, '--output-raw'],
                            input='Wie spät ist es? Sag mir bitte die Uhrzeit.'.encode(),
                            capture_output=True, check=True, timeout=30)
    audio = np.frombuffer(result.stdout[:len(result.stdout)//2*2], dtype=np.int16)
    audio = _resample(audio, _model_sample_rate(model), 16000)
    return (audio.astype(float) / max(abs(audio.astype(float))) * 120).astype(np.int16)


def replay(monkeypatch, audio, overflow=False):
    class Stream:
        offset = 0

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self, size):
            block = audio[self.offset:self.offset+size]
            self.offset += size
            block = np.pad(block, (0, size-len(block)))
            return block.tobytes(), overflow

    monkeypatch.setitem(sys.modules, 'sounddevice', SimpleNamespace(RawInputStream=lambda **_: Stream()))


def test_quiet_command_at_activation_keeps_first_word(monkeypatch, quiet_speech):
    # Every sample is below the old RMS floor, and speech starts immediately.
    assert max(abs(quiet_speech.astype(int))) == 120
    replay(monkeypatch, quiet_speech)
    result = stt.record_until_silence(start_timeout=5)
    assert len(result) >= len(quiet_speech)
    np.testing.assert_array_equal(result[:len(quiet_speech)], quiet_speech)
    assert len(result) <= len(quiet_speech) + 16000


def test_silence_times_out_instead_of_becoming_command(monkeypatch):
    replay(monkeypatch, np.zeros(16000, dtype=np.int16))
    with pytest.raises(TimeoutError, match='kein Befehl'):
        stt.record_until_silence(start_timeout=.05)


def test_overflow_is_reported_instead_of_transcribing_corrupted_audio(monkeypatch):
    replay(monkeypatch, np.zeros(800, dtype=np.int16), overflow=True)
    with pytest.raises(RuntimeError, match='übergelaufen'):
        stt.record_until_silence()


def test_capture_failure_is_visible_in_voice_status(monkeypatch):
    from speech.controller import VoiceController
    voice = VoiceController(Mock(), threading.Lock())
    voice._wachwort_pflicht = False
    voice.briefing_enabled = False
    voice._speak = Mock()
    monkeypatch.setattr(stt, 'record_until_silence', Mock(side_effect=RuntimeError('device disconnected')))
    voice._run()
    status = voice.status()
    assert status['state'] == 'fehler'
    assert status['error'] == 'device disconnected'
    assert any(e['kind'] == 'error' for e in voice.events()['events'])
