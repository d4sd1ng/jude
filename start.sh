#!/bin/bash
cd "$(dirname "$0")/AGENT"

# Server bindet auf 0.0.0.0 (LAN-Zugriff), aber _origin_guard in web/app.py
# laesst standardmaessig nur Loopback-Hosts durch - zustandsaendernde Anfragen
# (POST/PUT/DELETE) von anderen Geraeten im Netzwerk wuerden sonst mit 403
# abgewiesen (11.09.2026, Copilot-PR-Review auf PR #10). Eigene LAN-IP daher
# automatisch in die Allowlist aufnehmen.
LAN_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
if [ -n "$LAN_IP" ]; then
  export JUDE_ALLOWED_HOSTS="${JUDE_ALLOWED_HOSTS:+$JUDE_ALLOWED_HOSTS,}$LAN_IP"
fi

# Desktop owns its server and browser process group until the window closes.
exec ../.venv/bin/python main.py --desktop --host 0.0.0.0 --port "${JUDE_PORT:-8765}" --voice
