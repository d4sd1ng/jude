from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.request import urlopen

from services.lifecycle import RESTART_EXIT_CODE


def _has_webview_backend() -> bool:
    for module in ('gi', 'PyQt6', 'PyQt5', 'PySide6', 'PySide2'):
        try:
            __import__(module)
            return True
        except ImportError:
            continue
    return False


def _open_browser_app(url: str, profile: str):
    for browser in ('brave-browser', 'chromium', 'chromium-browser',
                    'google-chrome', 'google-chrome-stable'):
        path = shutil.which(browser)
        if path:
            # A separate profile prevents handoff to an existing browser process.
            return subprocess.Popen(
                [path, f'--app={url}', '--class=Jude', f'--user-data-dir={profile}',
                 '--no-first-run', '--disable-background-mode'],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True)
    return None


def _terminate(process) -> None:
    if process is None:
        return
    if os.name == 'posix':
        # The group may still contain children after the parent has exited.
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(process.pid, sig)
            except ProcessLookupError:
                break
            if sig == signal.SIGTERM:
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
    elif process.poll() is None:
        subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    process.wait()


def _server(host: str, port: int):
    env = dict(os.environ, JUDE_DESKTOP_SUPERVISED='1')
    return subprocess.Popen(
        [sys.executable, '-m', 'uvicorn', 'web.app:app', '--host', host,
         '--port', str(port), '--log-level', 'warning'],
        env=env, cwd=Path(__file__).resolve().parents[1], start_new_session=True)


def _wait_ready(server, url: str, timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError('Jude-Server konnte nicht starten (Port bereits belegt?).')
        try:
            # A TCP response also works when GUI authentication is enabled.
            from urllib.error import HTTPError
            try:
                with urlopen(url, timeout=.5):
                    return
            except HTTPError:
                return
        except OSError:
            time.sleep(.1)
    raise RuntimeError('Jude-Server ist nach 30 Sekunden nicht bereit.')


def run_gui(host: str = '127.0.0.1', port: int = 8765) -> None:
    """The headless starter owns the same isolated server group as desktop."""
    closing = threading.Event()
    handlers = {sig: signal.signal(sig, lambda *_: closing.set())
                for sig in (signal.SIGINT, signal.SIGTERM)}
    server = None
    try:
        while not closing.is_set():
            server = _server(host, port)
            while server.poll() is None and not closing.wait(.1):
                pass
            code = server.poll()
            _terminate(server)
            server = None
            if code != RESTART_EXIT_CODE:
                break
    finally:
        _terminate(server)
        for sig, handler in handlers.items():
            signal.signal(sig, handler)


def run_desktop(host: str = '127.0.0.1', port: int = 8765) -> None:
    connect_host = '127.0.0.1' if host in {'0.0.0.0', '::'} else host
    url = f'http://{connect_host}:{port}'
    # Reject an occupied port before starting or opening an unrelated GUI.
    import socket
    with socket.socket() as probe:
        if probe.connect_ex((connect_host, port)) == 0:
            raise RuntimeError('Jude-Port ist bereits belegt. Bestehende Instanz zuerst beenden.')
    server = browser = None
    closing = threading.Event()
    previous_handlers = {}
    for sig in (signal.SIGINT, signal.SIGTERM):
        previous_handlers[sig] = signal.signal(sig, lambda *_: closing.set())
    try:
        with tempfile.TemporaryDirectory(prefix='jude-browser-') as profile:
            server = _server(host, port)
            _wait_ready(server, url)
            prefer_webview = os.getenv('JUDE_DESKTOP_USE_WEBVIEW', '').lower() in {'1', 'true', 'yes', 'on'}
            if not prefer_webview:
                browser = _open_browser_app(url, profile)
            if browser is None:
                if not _has_webview_backend():
                    raise RuntimeError('Kein Desktop-Backend verfügbar: Chromium/Brave oder pywebview installieren.')
                import webview
                window = webview.create_window('Jude', url, width=1280, height=850,
                                               min_size=(820, 600))

                def watch_server():
                    while not closing.wait(.1):
                        if server.poll() is not None:
                            if server.returncode == RESTART_EXIT_CODE:
                                restart_server()
                            else:
                                window.destroy()
                                return
                    window.destroy()

                def restart_server():
                    nonlocal server
                    _terminate(server)
                    server = _server(host, port)
                    _wait_ready(server, url)

                webview.start(watch_server)
                closing.set()
            else:
                while not closing.wait(.1) and browser.poll() is None:
                    if server.poll() is not None:
                        if server.returncode == RESTART_EXIT_CODE:
                            _terminate(server)
                            server = _server(host, port)
                            _wait_ready(server, url)
                        else:
                            break
            _terminate(browser)
            browser = None
            _terminate(server)
            server = None
    finally:
        _terminate(browser)
        _terminate(server)
        for sig, handler in previous_handlers.items():
            signal.signal(sig, handler)
