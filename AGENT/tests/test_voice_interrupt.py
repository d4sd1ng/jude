from __future__ import annotations

import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from speech.controller import VoiceController
from speech import tts, stt


@pytest.fixture
def voice(monkeypatch):
    controller = VoiceController(Mock(), threading.Lock())
    monkeypatch.setitem(sys.modules, 'sounddevice', SimpleNamespace(stop=Mock()))
    monkeypatch.setattr(controller, '_listen_for_interrupt', lambda finished: finished.wait())
    yield controller
    controller.shutdown()


@pytest.mark.parametrize('command', ['Stopp!', 'Jude, stop.', 'Ruhe', 'Sei still',
                                    'Jude hör auf zu reden', 'Jude Zapfenstreich'])
def test_stop_commands_bypass_agent(voice, command):
    token = voice.generation()
    assert voice.handle_command(command)
    assert voice.generation() != token
    voice.agent.process_input.assert_not_called()


@pytest.mark.parametrize('text', ['Erkläre einen Stop-Loss', 'Der Bus hält am Stop',
                                 'Schreibe bitte das Wort stopp', 'Wie geht es dir?'])
def test_conversation_is_not_a_stop_command(voice, text):
    assert not voice.handle_command(text)


def test_interrupt_stops_playing_and_invalidates_queued_answers(voice, monkeypatch):
    started, cancelled = threading.Event(), threading.Event()
    spoken = []

    def fake_speak(text, should_stop):
        spoken.append(text)
        started.set()
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if should_stop():
                cancelled.set()
                return
            time.sleep(.005)
        raise AssertionError('Playback did not stop')

    monkeypatch.setattr(tts, 'speak', fake_speak)
    voice._thread = SimpleNamespace(is_alive=lambda: True, join=lambda **_: None)
    voice.speak_answer('first')
    assert started.wait(1)
    voice.speak_answer('queued old answer')
    voice.interrupt()
    assert cancelled.wait(.3)
    voice._speak_executor.shutdown(wait=True)
    assert spoken == ['first']


def test_late_answer_after_stop_is_not_spoken(voice, monkeypatch):
    speak = Mock()
    monkeypatch.setattr(tts, 'speak', speak)
    voice._thread = SimpleNamespace(is_alive=lambda: True, join=lambda **_: None)
    token = voice.generation()
    voice.interrupt()
    voice.speak_answer('answer completed after stop', generation=token)
    voice._speak_executor.shutdown(wait=True)
    speak.assert_not_called()


def test_new_answer_can_speak_after_previous_interruption(voice, monkeypatch):
    speak = Mock()
    monkeypatch.setattr(tts, 'speak', speak)
    voice._thread = SimpleNamespace(is_alive=lambda: True, join=lambda **_: None)
    voice.interrupt()
    voice.speak_answer('new request')
    voice._speak_executor.shutdown(wait=True)
    assert speak.call_args.args[0] == 'new request'


def test_interrupt_during_greeting_does_not_start_briefing(voice, monkeypatch):
    token = voice.generation()
    voice.interrupt()
    voice._speak_briefing(generation=token)
    voice.agent.process_input.assert_not_called()
    assert voice.briefing is None


def test_listener_hears_stop_while_speaking(voice, monkeypatch):
    monkeypatch.undo()
    finished = threading.Event()
    monkeypatch.setattr(stt, 'record_until_silence', lambda **_: [1, 2])
    monkeypatch.setattr(stt, 'transcribe', lambda _: 'Jude stopp')
    monkeypatch.setitem(sys.modules, 'sounddevice', SimpleNamespace(stop=Mock()))
    token = voice.generation()
    voice._listen_for_interrupt(finished)
    assert voice.generation() != token
    voice.agent.process_input.assert_not_called()


def test_piper_synthesis_is_cancelled_and_child_reaped(monkeypatch):
    real_popen = subprocess.Popen
    child_started = threading.Event()
    children = []

    def slow_piper(*args, **kwargs):
        child = real_popen([sys.executable, '-c', 'import time; time.sleep(20)'], **kwargs)
        children.append(child)
        child_started.set()
        return child

    monkeypatch.setattr(tts, '_default_model', lambda: 'test-voice.onnx')
    monkeypatch.setattr(tts, '_piper_binary', lambda: 'test-piper')
    monkeypatch.setattr(tts.subprocess, 'Popen', slow_piper)
    stop = threading.Event()
    errors = []

    def run():
        try:
            tts.speak('A long synthesis', should_stop=stop.is_set)
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    assert child_started.wait(1)
    stop.set()
    thread.join(timeout=1)
    assert not thread.is_alive()
    assert not errors
    assert children[0].poll() is not None


def test_already_cancelled_output_does_not_spawn_piper(monkeypatch):
    monkeypatch.setattr(tts, '_default_model', lambda: 'test-voice.onnx')
    monkeypatch.setattr(tts, '_piper_binary', lambda: 'test-piper')
    popen = Mock()
    monkeypatch.setattr(tts.subprocess, 'Popen', popen)
    tts.speak('stale answer', should_stop=lambda: True)
    popen.assert_not_called()


def test_finished_listener_cannot_interrupt_a_later_answer(voice, monkeypatch):
    monkeypatch.undo()
    finished = threading.Event()
    monkeypatch.setattr(stt, 'record_until_silence', lambda **_: [1, 2])

    def late_transcript(_):
        finished.set()
        return 'stopp'

    monkeypatch.setattr(stt, 'transcribe', late_transcript)
    token = voice.generation()
    voice._listen_for_interrupt(finished)
    assert voice.generation() == token


def test_active_microphone_capture_closes_when_cancelled(monkeypatch):
    closed = []

    class Input:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            closed.append(True)

        def read(self, size):
            raise AssertionError('Cancelled capture must not read microphone data')

    monkeypatch.setitem(sys.modules, 'sounddevice', SimpleNamespace(RawInputStream=lambda **_: Input()))
    audio = stt.record_until_silence(should_stop=lambda: True)
    assert len(audio) == 0
    assert closed == [True]
