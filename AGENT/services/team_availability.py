"""Pausenstatus fuer geplante und interne Agentenauftraege."""
from __future__ import annotations


def paused_spec(team, name: str | None) -> dict | None:
    if team is None or not name:
        return None
    spec = team.get(str(name))
    if isinstance(spec, dict) and spec.get("pausiert"):
        return spec
    return None


def delegation_pause_blocker(team, task: dict) -> str | None:
    if task.get("action_type") != "tool" or task.get("tool") != "delegate_to_agent":
        return None
    name = (task.get("tool_args") or {}).get("name")
    spec = paused_spec(team, name)
    return str(spec.get("name") or name) if spec else None


def paused_names(team) -> list[str]:
    if team is None:
        return []
    specs = team.list()
    if not isinstance(specs, list):
        return []
    return sorted(str(spec.get("name")) for spec in specs
                  if isinstance(spec, dict) and spec.get("name") and spec.get("pausiert"))
