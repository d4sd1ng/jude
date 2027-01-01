# Architekturregeln: Jude

Aus bestehenden Vorgaben in project_overview.md und task_contract.md übernommen.

- Code liegt in AGENT/; Laufzeitdaten liegen im zentralen Datenverzeichnis.
- Pfade werden über AGENT/core/paths.py aufgelöst; keine absoluten Pfade in Modulen.
- Web-GUI, Desktop und Sprachsteuerung verwenden dieselben Dienste.
- Modellaufrufe laufen über die vorhandenen Router und Provider-Adapter.
- Kontextlänge, max_tokens und Fähigkeits-Tags werden nicht zur Optimierung gekürzt.
- Änderungen erfordern Python-Kompilierung und gezielte Funktionstests.

## Aktueller Auftrag

- Beenden über die GUI beendet den Jude-Prozess einschließlich seiner Hintergrundarbeit.
- Dolphin ist Judes Standard; benötigte andere Modelle gelten nur für den jeweiligen Auftrag.
- Sprachausgabe ist über GUI, Texteingabe und Sprachkommandos abbrechbar.
- Umsetzung über einen Pull Request; lokaler Quellstand ist maßgeblich.
