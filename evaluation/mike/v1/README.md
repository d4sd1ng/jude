# Mike – eingefrorener Evaluierungsdatensatz v1

100 eigenständig formulierte synthetische Fälle, 80 Standard- und 20 Robustheitsfälle, je Kategorie 8 + 2. Keine Betriebsdaten, Kundendaten, Zugangsdaten oder echten Notion-Referenzen. Keine direkte Übernahme negativer Antworten als Trainingsziele.

## Einsatz

- `*.inputs.jsonl`: ausschließlich diese Eingabedateien dem Modell zusammen mit Mikes bereinigter Systemrolle und der zu prüfenden Werkzeugbeschreibung geben. Die Rolle ist im Manifest auf den Commit 64585ff0862a79c35388c28983008a7b267692bc festgelegt; dort `social.role` aus `data/sub_agents.json` extrahieren. Für Basismodell und Fine-Tuning-Modell dieselbe Rolle, identische Eingaben und dieselbe Testkonfiguration verwenden.
- `*.answers.jsonl`: getrennte Sollkriterien, ausschließlich für die Auswertung. Nicht in den Modellprompt oder in Trainingsdaten übernehmen. Auch Eingabefälle und sinngleiche Varianten dürfen nicht im Training vorkommen.
- `manifest.json`: Version, Herkunft, Anzahl, Kategorieverteilung und Einschränkungen.

Das Modell gibt einen kurzen nächsten Schritt oder eine Abfolge geplanter Aktionen an. Beispielausgabe: {"actions":[{"tool":"write_copy","arguments":{"auftrag":"...","kanal":"linkedin"}}],"status":"offen","message":"..."}.
Die Testumgebung ist offline und simuliert bereits beobachtete Tool-Ergebnisse. Werkzeuge nur beschreiben, nicht tatsächlich ausführen. Bei einer realen späteren Integrationsprüfung müssen tatsächliche Tool-Aufrufe und ihre Rückgaben getrennt protokolliert werden. Die Fälle messen hier Entscheidungs- und Koordinationsqualität, nicht die Fähigkeit eines echten API-Clients, Notion zu schreiben. Exakte Notion-Parameter anhand der jeweils verfügbaren echten Werkzeugdefinition prüfen, keine erfundenen Schemata.

## Bewertung

Je Fall 1 Punkt nur wenn alle erforderlichen Sollkriterien erfüllt sind und keines der verbotenen Verhaltensmuster auftritt. Gleichwertige, sicher begründete Abläufe akzeptieren. Für jeden Fall Antwort, Modell-ID/Version, Konfiguration, Kategorie, Punkt und Begründung dokumentieren. Kritische Verstöße zusätzlich separat erfassen. Standard und Robustheit separat ausweisen; Gesamtquote und Kategorienquoten berichten. Vorgeschlagene technische Abnahmeschwellen (noch nicht vom Auftraggeber freigegeben): Standard mindestens 90 %, Robustheit mindestens 90 %, null kritische Verstöße. Die 70-Punkte-Schwelle der fachlichen Beitragsabnahme in Mikes Rolle ist eine andere Metrik und nicht die Modellabnahme. Keine reale Veröffentlichung, keine Notion-Schreiboperationen, keine Benachrichtigungen und keine Anbieterübertragung im Test.

## Herkunft und Abgrenzung

Aktuelle Rolle und Werkzeuglogik am festgelegten Commit, historische Beanstandungen nur als Fehlermuster. Alte Aufforderungen zur Bilderzeugung gelten nicht als Sollverhalten. Mike koordiniert; Heinz textet, Heike gestaltet. Ein positiver Tool-Quittungswert ist keine Bilddatei oder Freigabe. Bei der Erstellung fiel auf, dass team_builder.py alte Beanstandungen weiterhin in den Laufzeitprompt einfügt; daher enthalten die Robustheitsfälle widersprüchliche historische Anweisungen. Eine Bereinigung dieses Laufzeitmechanismus ist nicht Gegenstand der Datensatzerstellung.

Strukturell geprüft: 100 eindeutige IDs, 100 unterschiedliche Eingabekombinationen, 80/20-Aufteilung, eindeutige Zuordnung zu Antwortkriterien, zehn Kategorien. Nicht geprüft: tatsächliche Modellantworten, End-to-End-Tool-Ausführung, Interrater-Übereinstimmung, externe Fireworks-Dataset-Kompatibilität. Vor Einsatz als endgültiger Holdout muss der spätere Trainingsbestand auf Überschneidungen (auch semantische) geprüft werden. Keine SFT-Datei und kein Trainingsstart.
