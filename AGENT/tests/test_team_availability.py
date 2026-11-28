from unittest.mock import Mock

from services.team_availability import delegation_pause_blocker, paused_names, paused_spec
from services.scheduler import SchedulerService


def test_delegation_respects_pause_and_resume():
    team = Mock()
    spec = {"name": "scraper", "pausiert": True}
    team.get.return_value = spec
    task = {"action_type": "tool", "tool": "delegate_to_agent", "tool_args": {"name": "scraper"}}
    assert delegation_pause_blocker(team, task) == "scraper"
    spec["pausiert"] = False
    assert delegation_pause_blocker(team, task) is None


def test_unrelated_tasks_are_unchanged():
    team = Mock()
    assert delegation_pause_blocker(team, {"action_type": "tool", "tool": "run_backup"}) is None
    team.get.assert_not_called()


def test_pause_lookup_and_names():
    team = Mock()
    team.get.return_value = None
    assert paused_spec(team, "missing") is None
    assert paused_spec(None, "scraper") is None
    team.list.return_value = [{"name": "content", "pausiert": False},
                              {"name": "redakteur", "pausiert": True},
                              {"name": "designer", "pausiert": True}, {"name": "analyst"}]
    assert paused_names(team) == ["designer", "redakteur"]


def test_scheduler_does_not_run_paused_agent(tmp_path):
    agent = Mock()
    agent.team.get.return_value = {"name": "scraper", "pausiert": True}
    scheduler = SchedulerService(agent=agent)
    scheduler.path = tmp_path / "tasks.json"
    task = scheduler.create("Trend", "tool", every_minutes=15, tool="delegate_to_agent",
                            tool_args={"name": "scraper", "task": "test"}, speak=False)
    assert scheduler.list()[0]["blockiert_durch_pause"] == "scraper"
    assert scheduler.tick() == []
    assert not scheduler.dispatch_now("scraper", "test")
    scheduler._verarbeite(task)
    agent.tools.execute.assert_not_called()
    assert scheduler.list()[0]["last_run"] is None
