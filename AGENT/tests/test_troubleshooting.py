import json
import subprocess
from unittest.mock import Mock

import pytest

from core.tool_registry import ToolRegistry
from services.troubleshooting import TroubleshootingService
from tools.troubleshooting import register_context


@pytest.fixture
def service(monkeypatch):
    monkeypatch.setattr('services.troubleshooting.audit', lambda *a, **k: None)
    return TroubleshootingService(Mock())


def test_registered_diagnostics_execute_and_mark_untrusted(monkeypatch):
    monkeypatch.setattr('services.troubleshooting.subprocess.run', lambda *a, **k:
                        subprocess.CompletedProcess(a[0], 0, 'measured-state', ''))
    registry = ToolRegistry()
    register_context(registry)
    result = registry.execute('system_diagnose', {'area': 'system'})
    assert 'measured-state' in result
    assert 'EXTERNE, NICHT VERTRAUENSWÜRDIGE DATEN' in result


def test_stopped_application_started_and_checked(service):
    service._run = Mock(side_effect=[{'output': 'failed', 'exit_code': 3},
                                    {'output': '', 'exit_code': 0},
                                    {'output': 'active', 'exit_code': 0}])
    result = service.repair('start_service', service='ollama')
    assert result['status'] == 'verified'
    service.confirmations.request.assert_not_called()
    assert service._run.call_args_list[1].args == (['systemctl', 'start', '--', 'ollama.service'], 'local')


@pytest.mark.parametrize('action,unit', [('restart_service', 'nginx'), ('start_service', 'sshd'),
                                        ('start_service', 'postgresql'), ('start_service', 'unknown')])
def test_sensitive_or_unknown_changes_wait_for_confirmation(service, action, unit):
    service._run = Mock()
    service.repair(action, service=unit)
    service._run.assert_not_called()
    assert service.confirmations.request.call_args.args[0] == 'shell_command'


def test_audio_restart_is_automatic_but_not_audio_function_proof(service):
    service._run = Mock(side_effect=[{'output': 'active', 'exit_code': 0},
                                    {'output': '', 'exit_code': 0}, {'output': 'active', 'exit_code': 0}])
    result = service.repair('restart_service', service='wireplumber', user=True)
    assert result['status'] == 'verified'
    assert 'kein Beweis' in result['note']
    service.confirmations.request.assert_not_called()


def test_failed_repair_is_not_reported_as_fixed(service):
    service._run = Mock(side_effect=[{'output': 'failed', 'exit_code': 3},
                                    {'output': 'denied', 'exit_code': 1}, {'output': 'failed', 'exit_code': 3}])
    assert service.repair('start_service', service='ollama')['status'] == 'failed'


@pytest.mark.parametrize('unit', ['--help', 'ollama; touch bad', 'foo\nbar', 'foo*'])
def test_service_injection_rejected(service, unit):
    with pytest.raises(ValueError):
        service.repair('start_service', service=unit)


def test_remote_host_must_be_approved(service, monkeypatch):
    monkeypatch.setattr(service.ssh, 'allowed_hosts', lambda: ['pi'])
    with pytest.raises(PermissionError):
        service.diagnose(host='other')


def test_remote_diagnostic_preserves_host_key_checks(service, monkeypatch):
    monkeypatch.setattr(service.ssh, 'allowed_hosts', lambda: ['pi'])
    run = Mock(return_value=subprocess.CompletedProcess([], 0, 'Linux pi', ''))
    monkeypatch.setattr('services.troubleshooting.subprocess.run', run)
    service.diagnose(host='pi')
    assert 'StrictHostKeyChecking=yes' in run.call_args.args[0]
    assert run.call_args.args[0][-3:] == ['--', 'pi', 'systemctl --failed --no-pager']


def test_remote_repair_confirmation_keeps_target(service, monkeypatch):
    monkeypatch.setattr(service.ssh, 'allowed_hosts', lambda: ['pi'])
    service.repair('restart_service', host='pi', service='nginx')
    args = service.confirmations.request.call_args.args
    assert args[0] == 'ssh_command'
    assert args[2] == {'host': 'pi', 'command': 'systemctl restart -- nginx.service'}


def test_missing_utility_is_reported(service, monkeypatch):
    monkeypatch.setattr('services.troubleshooting.subprocess.run', Mock(side_effect=FileNotFoundError('missing')))
    result = service.diagnose('audio')
    assert all(check['exit_code'] is None for check in result['checks'])


@pytest.mark.parametrize('prompt', ['Mikrofon funktioniert nicht', 'Server down', 'audio not working',
                                    'diagnose my Pi', 'repariere das Netzwerk'])
def test_system_problems_route_to_tool_capable_models(prompt, monkeypatch):
    from core.model_router import ModelRouter
    monkeypatch.setenv('JUDE_PAID_MODELS_ENABLED', 'false')
    router = ModelRouter()
    assert router._is_actionable(prompt)
    assert 'tools' in router.select_model(prompt, needs_tools=True).tags


def test_unreachable_remote_stops_without_repeating_connection(service, monkeypatch):
    monkeypatch.setattr(service.ssh, 'allowed_hosts', lambda: ['pi'])
    run = Mock(return_value=subprocess.CompletedProcess([], 255, '', 'connection refused'))
    monkeypatch.setattr('services.troubleshooting.subprocess.run', run)
    result = service.diagnose(host='pi')
    assert len(result['checks']) == 1
    assert run.call_count == 1
