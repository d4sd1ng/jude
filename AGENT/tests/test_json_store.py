import json
import pytest
from core.json_store import atomic_write_json


def test_atomic_write_preserves_previous_file_on_failure(tmp_path):
    path = tmp_path / "data.json"
    atomic_write_json(path, {"ok": True})
    with pytest.raises(TypeError):
        atomic_write_json(path, {"bad": object()})
    assert json.loads(path.read_text()) == {"ok": True}
    assert list(tmp_path.iterdir()) == [path]
