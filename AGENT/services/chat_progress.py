"""Request-local progress, including reasoning actually returned by a provider."""
from __future__ import annotations

from contextvars import ContextVar
from copy import deepcopy
from threading import RLock
import time
import uuid

_current = ContextVar('jude_chat_progress', default=None)


def active() -> bool:
    return _current.get() is not None


def emit(kind: str, text: str, model: str = '') -> None:
    progress = _current.get()
    if progress is not None:
        progress.add(kind, text, model)


class ChatProgress:
    def __init__(self):
        self._lock = RLock()
        self._state = {'id': '', 'state': 'idle', 'started_at': None, 'finished_at': None, 'request': '', 'events': []}

    def begin(self, request: str):
        with self._lock:
            self._state = {'id': uuid.uuid4().hex, 'state': 'running', 'started_at': time.time(),
                           'finished_at': None, 'request': request, 'events': []}
        return _current.set(self)

    def add(self, kind: str, text: str, model: str = ''):
        with self._lock:
            events = self._state['events']
            if kind == 'thinking' and events and events[-1]['kind'] == kind and events[-1]['model'] == model:
                events[-1]['text'] += text
            else:
                events.append({'kind': kind, 'text': text, 'model': model, 'at': time.time()})

    def finish(self, token, failed=False):
        with self._lock:
            self._state['state'] = 'error' if failed else 'done'
            self._state['finished_at'] = time.time()
        _current.reset(token)

    def snapshot(self):
        with self._lock:
            return deepcopy(self._state)


class InteractiveModelLock:
    """Serialize provider calls, letting a waiting conversation go next."""
    def __init__(self):
        from threading import Condition
        self._condition = Condition()
        self._owner = None
        self._depth = 0
        self._interactive_waiters = 0

    def __enter__(self):
        from threading import get_ident
        current = get_ident()
        interactive = active()
        with self._condition:
            if self._owner == current:
                self._depth += 1
                return self
            if interactive:
                self._interactive_waiters += 1
            try:
                self._condition.wait_for(lambda: self._owner is None and
                                         (interactive or not self._interactive_waiters))
                self._owner, self._depth = current, 1
            finally:
                if interactive:
                    self._interactive_waiters -= 1
        return self

    def __exit__(self, *args):
        with self._condition:
            self._depth -= 1
            if not self._depth:
                self._owner = None
                self._condition.notify_all()
