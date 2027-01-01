"""Bounded Linux diagnostics and repairs, locally or on approved SSH hosts."""
from __future__ import annotations

import re
import shlex
import subprocess

from services.database import audit
from services.remote import SSHService


CHECKS = {
    'system': [['uname', '-a'], ['uptime'], ['free', '-m'], ['systemctl', '--failed', '--no-pager']],
    'storage': [['df', '-h'], ['df', '-i'], ['lsblk', '-o', 'NAME,SIZE,FSTYPE,MOUNTPOINTS']],
    'network': [['ip', '-brief', 'address'], ['ip', 'route'], ['resolvectl', 'status']],
    'audio': [['pactl', 'info'], ['pactl', 'list', 'short', 'sinks'], ['pactl', 'list', 'short', 'sources'], ['wpctl', 'status']],
    'bluetooth': [['rfkill', 'list'], ['bluetoothctl', 'show']],
    'containers': [['docker', 'ps', '-a'], ['docker', 'system', 'df']],
}
# Starting a stopped application is bounded; restarting active production services is not.
STARTABLE = {'ollama.service', 'nginx.service', 'caddy.service', 'apache2.service'}
USER_STARTABLE = {'pipewire.service', 'pipewire-pulse.service', 'wireplumber.service'}
SECURITY_UNITS = ('ssh', 'firewall', 'ufw', 'nft', 'iptables', 'fail2ban', 'polkit')


class TroubleshootingService:
    def __init__(self, confirmations=None):
        self.confirmations = confirmations
        self.ssh = SSHService()

    def _run(self, argv: list[str], host: str) -> dict:
        if host == 'local':
            command = argv
        else:
            self.ssh._check(host)
            if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.@-]*', host):
                raise ValueError('Ungültiger SSH-Host.')
            # Troubleshooting must not change trust settings or enroll new host keys.
            command = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                       '-o', 'StrictHostKeyChecking=yes', '--', host, shlex.join(argv)]
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=20)
            return {'command': shlex.join(argv), 'exit_code': result.returncode,
                    'output': (result.stdout + result.stderr)[-12000:]}
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {'command': shlex.join(argv), 'exit_code': None, 'output': str(exc)}

    @staticmethod
    def _unit(service: str) -> str:
        if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.@-]*', service):
            raise ValueError('Konkreten Service-Namen ohne Optionen oder Shell-Syntax angeben.')
        return service if service.endswith('.service') else service + '.service'

    def diagnose(self, area: str = 'system', host: str = 'local', service: str = '', user: bool = False) -> dict:
        if area in {'service', 'logs'}:
            unit = self._unit(service)
            command = (['systemctl', *(['--user'] if user else []), 'status', '--no-pager', '--', unit]
                       if area == 'service' else
                       ['journalctl', *(['--user'] if user else []), '-u', unit, '-n', '60', '--no-pager'])
            commands = [command]
        elif area in CHECKS:
            commands = CHECKS[area]
        else:
            raise ValueError('Unbekannter Diagnosebereich.')
        checks = []
        for command in commands:
            result = self._run(command, host)
            checks.append(result)
            if host != 'local' and result['exit_code'] in {None, 255}:
                break
        return {'host': host, 'area': area, 'checks': checks,
                'note': 'Gerätelisten beweisen kein funktionierendes Audio. Aufnahme/Wiedergabe separat prüfen.' if area == 'audio' else ''}

    def repair(self, action: str, host: str = 'local', service: str = '', user: bool = False) -> dict:
        if action == 'flush_dns':
            command = ['resolvectl', 'flush-caches']
            verify = ['resolvectl', 'statistics']
        elif action in {'start_service', 'restart_service'}:
            unit = self._unit(service)
            prefix = ['systemctl', *(['--user'] if user else [])]
            command = [*prefix, 'start' if action == 'start_service' else 'restart', '--', unit]
            allowed = USER_STARTABLE if user else STARTABLE
            # A service restart can disrupt writes, access or security even if restartable.
            if (action == 'restart_service' and not (user and unit in USER_STARTABLE)) or unit not in allowed or any(s in unit.lower() for s in SECURITY_UNITS):
                return self._request(command, host)
            before = self._run([*prefix, 'is-active', '--', unit], host)
            if action == 'start_service' and before['output'].strip() == 'active':
                return {'host': host, 'status': 'already_active', 'before': before}
            if before['output'].strip() not in {'active', 'inactive', 'failed'}:
                return {'host': host, 'status': 'not_changed', 'before': before}
            verify = [*prefix, 'is-active', '--', unit]
        else:
            raise ValueError('Unbekannte Reparatur. Andere Befehle über request_command/ssh_run freigeben lassen.')
        audit('system_repair_attempt', host, {'command': shlex.join(command)}, True)
        result = self._run(command, host)
        after = self._run(verify, host)
        success = result['exit_code'] == 0 and after['exit_code'] == 0
        audit('system_repair_result', host, {'command': shlex.join(command), 'verified': success}, success)
        return {'host': host, 'status': 'verified' if success else 'failed', 'result': result, 'verification': after,
                'note': 'Service-/Befehlsprüfung, kein Beweis für vollständige Funktion. Ursprüngliches Problem erneut testen.'}

    def _request(self, command: list[str], host: str) -> dict:
        if self.confirmations is None:
            raise PermissionError('Bestätigungswarteschlange nicht verfügbar; keine Änderung.')
        text = shlex.join(command)
        if host == 'local':
            return self.confirmations.request('shell_command', f'Systemreparatur lokal: {text}', {'command': text})
        self.ssh._check(host)
        return self.confirmations.request('ssh_command', f'Systemreparatur auf {host}: {text}', {'host': host, 'command': text})
