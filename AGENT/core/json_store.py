"""Atomare JSON-Speicherung fuer gemeinsam genutzte Laufzeitdateien."""
from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path

JSON_WRITE_LOCK = threading.RLock()


def atomic_write_json(path: Path, value) -> None:
    with JSON_WRITE_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(value, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        finally:
            Path(tmp).unlink(missing_ok=True)
