"""Bounded process shutdown shared by browser GUI and desktop launcher."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

RESTART_EXIT_CODE = 75
_guard = threading.Lock()
_pending = False


def stop_descendants(pid: int) -> None:
    """Stop only children of this Jude instance, never shared Ollama/browser apps."""
    if os.name == 'nt':
        # /T includes the parent, so leave final exit to the caller on Windows.
        return
    parents = {}
    proc = Path('/proc')
    if not proc.is_dir():
        return
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / 'stat').read_text().rsplit(')', 1)[1].split()
            parents[int(entry.name)] = int(stat[1])
        except (OSError, ValueError, IndexError):
            continue
    children = set()
    frontier = {pid}
    while frontier:
        frontier = {child for child, parent in parents.items()
                    if parent in frontier and child not in children}
        children.update(frontier)
    for child in children:
        try:
            os.kill(child, signal.SIGTERM)
        except ProcessLookupError:
            pass
    if children:
        time.sleep(0.1)
    for child in children:
        try:
            os.kill(child, signal.SIGKILL)
        except ProcessLookupError:
            pass


def request_exit(cleanup, *, restart: bool = False) -> bool:
    """Return the HTTP response first; bound cleanup even if a worker hangs."""
    global _pending
    with _guard:
        if _pending:
            return False
        _pending = True

    def finish():
        # A browser must receive the response before the socket disappears.
        time.sleep(0.25)
        done = threading.Event()

        def clean():
            try:
                cleanup()
            finally:
                done.set()

        threading.Thread(target=clean, daemon=True, name='jude-cleanup').start()
        done.wait(3.0)
        stop_descendants(os.getpid())
        if restart and not os.getenv('JUDE_DESKTOP_SUPERVISED'):
            # Replace this process instead of detaching a second server.
            os.execv(sys.executable, [sys.executable, *sys.argv])
        os._exit(RESTART_EXIT_CODE if restart else 0)

    threading.Thread(target=finish, daemon=True, name='jude-exit').start()
    return True
