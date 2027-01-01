"""Expose bounded troubleshooting through Jude's existing tool loader."""
from core.tool_registry import Tool
from services.troubleshooting import CHECKS, TroubleshootingService


def register_context(registry, confirmations=None, **_):
    service = TroubleshootingService(confirmations)
    common = {'host': {'type': 'string', 'description': 'local oder freigegebener SSH-Alias von list_ssh_hosts'},
              'service': {'type': 'string'}, 'user': {'type': 'boolean'}}
    registry.register(Tool('system_diagnose',
        'Linux-PC, Server oder Pi prüfen: System, Speicher, Netzwerk, Audio, Bluetooth, Container, Services und Logs. Nur lesend.',
        service.diagnose, {'type': 'object', 'properties': {**common, 'area': {'type': 'string', 'enum': [*CHECKS, 'service', 'logs']}}},
        untrusted=True))
    registry.register(Tool('system_repair',
        'Begrenzte reversible Reparatur: DNS-Cache leeren oder gestoppte bekannte Dienste starten. '
        'Audio-Benutzerdienste dürfen neu starten. Andere Neustarts und Dienste benötigen Bestätigung. Danach ursprüngliche Funktion testen.',
        service.repair, {'type': 'object', 'properties': {**common, 'action': {'type': 'string',
        'enum': ['flush_dns', 'start_service', 'restart_service']}}, 'required': ['action']}))
