import json
from datetime import datetime as RealDatetime
from unittest.mock import Mock, patch

import pytest

from core.agent import Agent
from core.model_router import ModelSpec, OllamaAdapter
from core.tool_registry import ToolRegistry
from services.chat_progress import ChatProgress, active, emit


@pytest.mark.parametrize('query', ['Wie spät ist es?', 'Wie viel Uhr ist es?', 'What time is it?'])
def test_clock_reads_actual_time_without_model(query):
    router = Mock()
    agent = Agent(router, ToolRegistry())
    agent.memory = Mock()
    clock = Mock()
    clock.now.return_value.astimezone.return_value = RealDatetime(2026, 10, 16, 15, 47)
    with patch('datetime.datetime', clock):
        assert agent.process_input(query) == 'Es ist 15:47 Uhr.'
    router.call_with_fallback.assert_not_called()
    assert agent.last_model == 'system_clock'
    assert agent.progress.snapshot()['state'] == 'done'
    assert agent.progress.snapshot()['events'][-1]['text'] == 'Aktuelle Uhrzeit direkt von der lokalen Systemuhr gelesen.'
    assert not active()


def test_general_question_still_uses_model():
    router = Mock()
    router.context_budget.return_value = 8192
    router.call_with_fallback.return_value = {'role': 'assistant', 'content': 'Berlin', '_model': 'test'}
    agent = Agent(router, ToolRegistry())
    agent.memory = Mock()
    agent.memory.directive.return_value = None
    agent.memory.context.return_value = ''
    assert agent.process_input('Was ist die Hauptstadt von Deutschland?') == 'Berlin'
    router.call_with_fallback.assert_called_once()


def test_progress_is_request_local_and_does_not_invent_reasoning():
    progress = ChatProgress()
    token = progress.begin('test')
    emit('queue', 'waiting')
    progress.finish(token)
    emit('thinking', 'must not appear outside request')
    snapshot = progress.snapshot()
    assert [e['kind'] for e in snapshot['events']] == ['queue']
    token = progress.begin('new request')
    assert progress.snapshot()['events'] == []
    progress.finish(token)


def spec():
    return ModelSpec('local', 'ollama', 'test-model', 0, 0, 0, 1, 2048, 8192, ['lokal'], think=False)


def test_streamed_provider_reasoning_visible_before_final_response(monkeypatch):
    progress = ChatProgress()
    token = progress.begin('test')
    response = Mock(ok=True)

    def chunks():
        yield json.dumps({'message': {'thinking': 'provider thought'}, 'done': False}).encode()
        assert progress.snapshot()['events'][-1]['text'] == 'provider thought'
        yield json.dumps({'message': {'content': 'OK'}, 'done': False}).encode()
        yield json.dumps({'message': {}, 'done': True, 'prompt_eval_count': 7, 'eval_count': 2}).encode()

    response.iter_lines = chunks
    post = Mock(return_value=response)
    monkeypatch.setattr('core.model_router.requests.post', post)
    try:
        result = OllamaAdapter('http://localhost', num_retries=0).call(spec(), [{'role': 'user', 'content': 'test'}])
    finally:
        progress.finish(token)
    assert result['content'] == 'OK'
    assert result['usage'] == {'input_tokens': 7, 'output_tokens': 2}
    assert post.call_args.kwargs['json']['think'] is False
    assert post.call_args.kwargs['stream'] is True
    response.close.assert_called_once()


def test_incomplete_stream_is_an_error(monkeypatch):
    response = Mock(ok=True)
    response.iter_lines.return_value = iter([b'{"message":{"content":"partial"}}'])
    monkeypatch.setattr('core.model_router.requests.post', Mock(return_value=response))
    progress = ChatProgress()
    token = progress.begin('test')
    try:
        with pytest.raises(RuntimeError, match='vorzeitig'):
            OllamaAdapter('http://localhost', num_retries=0).call(spec(), [])
    finally:
        progress.finish(token)


def test_waiting_conversation_goes_before_background_calls():
    import threading
    from services.chat_progress import InteractiveModelLock
    lock = InteractiveModelLock()
    order = []
    worker_waiting = threading.Event()
    chat_waiting = threading.Event()

    def worker():
        worker_waiting.set()
        with lock:
            order.append('background')

    def chat():
        progress = ChatProgress()
        token = progress.begin('conversation')
        chat_waiting.set()
        try:
            with lock:
                order.append('chat')
        finally:
            progress.finish(token)

    with lock:
        background = threading.Thread(target=worker)
        interactive = threading.Thread(target=chat)
        background.start()
        assert worker_waiting.wait(2)
        interactive.start()
        assert chat_waiting.wait(2)
        # Wait until the interactive thread has registered its priority.
        with lock._condition:
            assert lock._condition.wait_for(lambda: lock._interactive_waiters == 1, timeout=2)
    interactive.join(2)
    background.join(2)
    assert order == ['chat', 'background']
