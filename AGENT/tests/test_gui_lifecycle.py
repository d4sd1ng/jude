import importlib.util
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from web import desktop


def wait_dead(pid, timeout=5):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        try:
            if Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[0] == 'Z':
                return
        except FileNotFoundError:
            return
        time.sleep(.05)
    pytest.fail(f'process {pid} survived shutdown')


@pytest.mark.skipif(sys.platform != 'linux', reason='Linux process group integration')
@pytest.mark.parametrize('restart', [False, True])
def test_gui_exit_stops_worker_children_and_non_daemon_threads(tmp_path, restart):
    marker = tmp_path / 'child.pid'
    code = '''
import subprocess, sys, threading, time
from pathlib import Path
from services.lifecycle import request_exit
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
Path(sys.argv[1]).write_text(str(child.pid))
threading.Thread(target=lambda: time.sleep(60)).start()
request_exit(lambda: None, restart=sys.argv[2] == 'True')
while True: time.sleep(1)
'''
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).parents[1]), JUDE_DESKTOP_SUPERVISED='1')
    parent = subprocess.Popen([sys.executable, '-c', code, str(marker), str(restart)], env=env,
                              start_new_session=True)
    try:
        assert parent.wait(timeout=6) == (75 if restart else 0)
        wait_dead(int(marker.read_text()))
    finally:
        desktop._terminate(parent)


@pytest.mark.skipif(sys.platform != 'linux', reason='Linux process group integration')
def test_window_close_reaps_server_and_its_child(tmp_path, monkeypatch):
    marker = tmp_path / 'child.pid'
    code = '''
import subprocess, sys, time
from pathlib import Path
p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])
Path(sys.argv[1]).write_text(str(p.pid))
while True: time.sleep(1)
'''
    server = subprocess.Popen([sys.executable, '-c', code, str(marker)], start_new_session=True)
    while not marker.exists():
        if server.poll() is not None:
            pytest.fail('fixture server failed')
        time.sleep(.02)
    browser = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(.3)'], start_new_session=True)
    monkeypatch.setattr(desktop, '_server', lambda *_: server)
    monkeypatch.setattr(desktop, '_wait_ready', lambda *_: None)
    monkeypatch.setattr(desktop, '_open_browser_app', lambda *_: browser)
    monkeypatch.delenv('JUDE_DESKTOP_USE_WEBVIEW', raising=False)
    try:
        desktop.run_desktop(port=0)
        assert server.poll() is not None
        assert browser.poll() is not None
        wait_dead(int(marker.read_text()))
    finally:
        desktop._terminate(server)
        desktop._terminate(browser)


def load_route(monkeypatch, name, stub):
    monkeypatch.setitem(sys.modules, 'web.app', stub)
    spec = importlib.util.spec_from_file_location('test_route_' + name,
        Path(__file__).parents[1] / 'web' / 'routes' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_typed_stop_bypasses_busy_agent_and_chat_locks(monkeypatch):
    import asyncio
    from speech.controller import VoiceController
    agent = Mock()
    busy = threading.Lock()
    busy.acquire()
    voice = VoiceController(agent, busy)
    voice.interrupt = Mock(return_value={})
    module = load_route(monkeypatch, 'chat', SimpleNamespace(
        agent=agent, agent_lock=busy, chat_lock=asyncio.Lock(), voice=voice))
    app = FastAPI()
    app.include_router(module.router)
    try:
        with TestClient(app) as client:
            result = client.post('/api/chat', json={'text': 'Jude, stopp!'})
        assert result.status_code == 200
        voice.interrupt.assert_called_once()
        agent.process_input.assert_not_called()
    finally:
        busy.release()
        voice.shutdown()


def test_shutdown_route_uses_bounded_exit(monkeypatch):
    from services import lifecycle
    request = Mock()
    monkeypatch.setattr(lifecycle, 'request_exit', request)
    module = load_route(monkeypatch, 'status', SimpleNamespace(**{
        key: Mock() for key in ('agent','ha','health','ict','mail','memory','system_monitor')}))
    app = FastAPI()
    app.include_router(module.router)
    with TestClient(app) as client:
        assert client.post('/api/system/shutdown').json() == {'shutdown': True}
    request.assert_called_once_with(module._cleanup)


@pytest.mark.skipif(sys.platform != 'linux', reason='Linux process group integration')
def test_headless_starter_reaps_leftover_server_children(tmp_path, monkeypatch):
    marker = tmp_path / 'headless-child.pid'
    code = "import subprocess,sys,time; from pathlib import Path; p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']); Path(sys.argv[1]).write_text(str(p.pid));time.sleep(.2)"
    server = subprocess.Popen([sys.executable, '-c', code, str(marker)], start_new_session=True)
    monkeypatch.setattr(desktop, '_server', lambda *_: server)
    try:
        desktop.run_gui(port=0)
        assert server.poll() is not None
        wait_dead(int(marker.read_text()))
    finally:
        desktop._terminate(server)
