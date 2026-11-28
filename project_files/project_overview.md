# Projekt-Überblick: Jude

Stand: 28.11.2026 (Repository-Konsolidierung; lokaler Laufzeitstand separat).

Jude ist ein lokaler, deutschsprachiger KI-Assistent mit FastAPI-Web-GUI
(Standardport 8765), Desktop/CLI, Sprachsteuerung (Whisper/Piper, eigene
Weck- und Schlafphrase), persistentem Gedächtnis und einem Team spezialisierter
Mitarbeiter für Nurovelle. Externe Dienste werden nur bei vorhandener
Konfiguration genutzt. Lokaler und Cloud-Betrieb sind zu unterscheiden.

## Architektur

- `AGENT/core/`: Agent, ToolRegistry, ModelRouter, AIRouter, TaskRegistry,
  zentrale Pfadauflösung in paths.py.
- `AGENT/config/models.yaml`: Modellkatalog, Kosten, Provider und Fallbacks.
  `task_registry.yaml` definiert getrennte Ketten für Chat, Routine, Text,
  Qualitätsentscheidung, Engineering und Datenanalyse.
- `AGENT/services/team.py`: Fassade; Registry, Builder, Runner, Feedback,
  Tools und ContentGate sind getrennte Module. Scheduler: begrenzte FIFO-
  Hintergrundausführung, Wiederholungen, laufende IDs und Sofort-Dispatch.
- `services/auftraege.py`, `services/review.py`, `services/confirmations.py`:
  Aufträge, fachliche Abnahme und separate Aktionsbestätigung.
- `AGENT/web/routes/` und `web/static/`: API und Cockpit; Vorschau in
  isolierten Frames. `speech/`: lokales Wakeword, STT und TTS.
- Weitere Dienste: Notion, Recherche, Dokumentwissen/RAG, OCR, E-Mail,
  Bilder, Coding, Wetter, Systemüberwachung, Backup.

## Team und Arbeitsfluss

Elf Rollen im bekannten Konfigurationsstand: engineer (Joana), outreach
(Bernd), scraper (Rasmus), designer (Heike), sequencer (Tom), leadmanager
(Frieda), content (Stefan), social (Mike), redakteur (Heinz),
projektleitung (Renate), analyst (Frank). Die tatsächlichen aktiven Rollen,
Modelle und Pausen werden aus der lokalen Laufzeitdatei
`data/sub_agents.json` gelesen; sie sind keine festen Repository-Defaults.

Rasmus/Frank recherchieren, Renate priorisiert und entscheidet über die
Qualität, Heinz liefert Text-Zuarbeit, Heike gestaltet, Mike/Stefan
koordinieren und reichen die beauftragten Erzeugnisse ein. Ein Auftrag bleibt
offen, wenn zwingende Zuarbeit fehlt. Pausen gelten auch für Scheduler- und
Sofort-Dispatch; sie werden nicht automatisch aufgehoben.

Auftrag → Bearbeitung → Vorlage → deterministische Gates → aktive
Qualitätsprüfung durch Renate → Benutzerabnahme oder Revision.
Keine automatische Veröffentlichung; keine automatische Freigabe nur wegen
einer hohen Revisionsrunde. Text-only und Layout-/Bildpflicht unterscheiden.

## Betrieb und Daten

Modelle: lokale Ollama-Modelle und konfigurierte Cloud-Provider. Modellwahl
nach Aufgabentyp, Werkzeugfähigkeit, Verfügbarkeit und Budget; keine
Kontextkürzung zur Beschleunigung. Gemessene historische Werte sind keine
aktuellen Provider- oder Hardwarezusagen. Qwen-Kontext wieder 16384.

`data/` (außer bestehenden Markenvorlagen), `models/`, `backups/`,
`images/` und operative Austauschdaten bleiben lokal/private Laufzeitdaten.
Beim Abgleich vor jedem Pull oder Merge sichern: .env, SQLite samt WAL/SHM,
Mitarbeiterrollen, Scheduler, Agentengedächtnisse, Logs und Vorlagen.
Eine frische Installation benötigt eine private Konfigurationssicherung.
Code und Laufzeitdaten nicht gegenseitig überschreiben.

## Entwicklungsstand

PR #11 wurde mit Merge-Commit f2b3ad5 in main integriert. #10 und #9 sind
inhaltlich enthalten, #7 bringt keine zusätzlichen Dateiänderungen.
Die Mike-Evaluation unter evaluation/mike/v1 bleibt unverändert.
Die Konsolidierung portiert verbleibende relevante Korrekturen aus
#4/#6, aktualisiert die Pausenlogik und trennt Laufzeitdaten vom Code.
Der lokale Stand und eine vollständige Regression sind separat zu prüfen.
