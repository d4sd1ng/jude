"""Dolphin default, per-task overrides and idle restoration without live models."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from core.agent import Agent
from core.ai_router import AIRouter
from core.model_router import ModelRouter
from core.task_registry import TaskRegistry
from services.chat_progress import ChatProgress


@pytest.fixture
def router(monkeypatch):
    monkeypatch.setattr(requests, 'get', Mock(side_effect=AssertionError('unexpected network request')))
    monkeypatch.setattr(requests, 'post', Mock(side_effect=AssertionError('unexpected network request')))
    return ModelRouter()


def test_conversation_uses_installed_dolphin_despite_learned_scores(router, monkeypatch):
    monkeypatch.setattr(router, '_learned_adjustment', lambda model, task: 10000 if model.name != 'local_dolphin' else -10000)
    spec = router.select_model('Hallo, wie geht es dir?', needs_tools=True)
    assert spec.name == 'local_dolphin'
    assert spec.model_name == 'dolphin-mistral:7b-v2'


def test_tool_task_switches_then_next_conversation_returns_to_dolphin(router):
    assert 'tools' in router.select_model('Prüfe das Repository', needs_tools=True).tags
    assert router.select_model('Danke, erzähl mir etwas Schönes.', needs_tools=True).name == 'local_dolphin'


def test_actual_jude_chat_route_honors_dolphin_with_loaded_tools(router, monkeypatch):
    execute = Mock(return_value={'content': 'Hallo'})
    monkeypatch.setattr(router, '_execute_chain', execute)
    ai = AIRouter(router, TaskRegistry())
    ai.generate('jude_chat', [{'role': 'user', 'content': 'Hallo'}], [{'type': 'function'}],
                force_model='local_dolphin')
    assert execute.call_args.args[0][0].name == 'local_dolphin'


def test_restore_waits_for_entire_task_and_all_concurrent_tasks(router, monkeypatch):
    post = Mock(return_value=Mock())
    monkeypatch.setattr(requests, 'post', post)
    router.begin_task()
    router.begin_task()
    router._letztes_lokales = router.models['local_qwen_coder']
    router.end_task()
    post.assert_not_called()
    router.end_task()
    assert post.call_args.kwargs['json']['model'] == 'dolphin-mistral:7b-v2'
    assert post.call_args.kwargs['json']['messages'] == []
    assert post.call_args.kwargs['json']['options']['num_ctx'] == router.models['local_dolphin'].context_length
    assert router._letztes_lokales.name == 'local_dolphin'


def test_startup_replaces_previously_loaded_qwen_but_never_during_task(router, monkeypatch):
    get = Mock(return_value=Mock(json=lambda: {'models': [{'name': 'qwen3:8b'}]}))
    post = Mock(return_value=Mock())
    monkeypatch.setattr(requests, 'get', get)
    monkeypatch.setattr(requests, 'post', post)
    router.begin_task()
    router.restore_standard_model(check_loaded=True)
    get.assert_not_called()
    router.end_task()
    router.restore_standard_model(check_loaded=True)
    assert post.call_args.kwargs['json']['model'] == 'dolphin-mistral:7b-v2'


@pytest.mark.parametrize('fails', [False, True])
def test_manual_override_is_task_scoped_including_failure(router, monkeypatch, fails):
    agent = Agent.__new__(Agent)
    agent.agent_name = 'jude'
    agent.router = router
    agent.force_model = 'local_qwen_coder'
    agent.progress = ChatProgress()
    router._letztes_lokales = router.models['local_qwen_coder']
    post = Mock(return_value=Mock())
    monkeypatch.setattr(requests, 'post', post)

    def process(text):
        assert agent.force_model == 'local_qwen_coder'
        if fails:
            raise RuntimeError('task failed')
        return 'done'

    agent._process_input = process
    if fails:
        with pytest.raises(RuntimeError, match='task failed'):
            agent.process_input('task')
    else:
        assert agent.process_input('task') == 'done'
    assert agent.force_model is None
    assert router._active_tasks == 0
    assert post.call_count == 1
    assert agent.progress.snapshot()['state'] == ('error' if fails else 'done')


def test_restore_failure_does_not_replace_successful_task_result(router, monkeypatch):
    agent = Agent.__new__(Agent)
    agent.agent_name, agent.router = 'jude', router
    agent.force_model = 'local_qwen_coder'
    agent.progress = ChatProgress()
    agent._process_input = lambda text: 'answer'
    router._letztes_lokales = router.models['local_qwen_coder']
    monkeypatch.setattr(requests, 'post', Mock(side_effect=requests.Timeout('warmup timed out')))
    assert agent.process_input('task') == 'answer'
    assert agent.force_model is None


def test_shutdown_never_reloads_a_model(router):
    router.begin_task()
    router._letztes_lokales = router.models['local_qwen_coder']
    router.shutdown()
    router.end_task()
    requests.post.assert_not_called()
    assert router._shutdown.is_set()
