# Entscheidungs-Log

Neueste zuerst. Jede Zeile: Datum · Entscheidung · Begründung/Messwert.

## 2026-08-16

- **Workflow v2 eingeführt** (Commit aef3ad9): Auftragsbuch mit Lebenszyklus,
  Revisionsbremse (max. 2 Runden, dann Vorbehalts-Freigabe an Tino),
  Chefprüfung mit Auftragskontext + Faktenblock + Beanstandungs-Historie,
  stündlicher Auftragswächter, Briefing-Segment „Schreibtisch",
  GUI-Meldungen, Prompt-Diagnose bei 3× gleicher Lehre. Grund: 21 Läufe →
  1 Vorlage; Bestellungen versickerten; Prüfer erfand in jeder Runde neue
  Einwände.
- **Groq-Modell → `openai/gpt-oss-120b`**: Groq schaltete
  llama-3.3-70b-versatile zum 16.08. ab. Nachfolger per /models verifiziert,
  Deutsch + Prüfformat getestet. Schlüssel `cloud_groq_llama` bewusst
  behalten (Referenzen in sub_agents.json und TEXT_MODELL). Kein tools-Tag
  bis zur Neumessung.
- **Anthropic-Provider-Timeout 60 s → 180 s**: 60 s riss lange
  Content-Generierungen (Newsletter-Konzept) mitten im Lauf ab.
- **429-Providersperre** (2× 429 → 15 min überspringen): OpenAI stand einen
  Tag auf 429 und kostete in jeder Fallback-Kette einen vergeblichen Versuch.
- **Scheduler**: Fehler-Strings („… fehlgeschlagen:") zählen als Fehler
  (vorher Schein-Erfolg); lange Werkzeug-Aufgaben laufen im Daemon-Thread,
  damit der chat_lock frei bleibt.
- **Governance-Dokumente eingeführt** (project_files/): Overview, Contract,
  Decision-Log, Todo — analog zum Homepage-Repo.

## 2026-08-15

- **Team-Läufe → Claude Haiku 4.5**: qwen3:8b brauchte auf der RX 580
  (Modell nur zu 73 % in der GPU) 9+ Minuten bis Timeout pro Lauf. Haiku:
  77–129 s, 1,5–11 Cent/Lauf. Von Tino freigegeben (~10 $/Monat je Marke,
  ~20 $ mit Politara). Heinz bleibt auf Groq (kostenlos), Judes Chat lokal.
- **Prompt-Caching im AnthropicAdapter aktiviert** (`cache_control`
  ephemeral): Doku-lastige Läufe schleppten 78k Input-Tokens pro Runde voll
  bezahlt mit; mit Caching nur noch 1,5k voll bezahlte Tokens.
- **Groq-Kontingent resettet pro UTC-Tag** (kontingent.py): Messung vom
  Vortag (82 % verbraucht) bremste sonst den Folgetag aus.
- **Chefprüfung weicht bei knappem Groq-Kontingent direkt auf Haiku aus**:
  die allgemeine Kette begann lokal und kostete gemessen 300 s Timeout.
- **Kontext von qwen NICHT reduziert** (16384 bleibt): Tino-Regel „Modelle
  werden niemals beschnitten" — Tempo stattdessen über Cloud-Arbeitsmodell.
- **Datenbestand in den Projektordner umgezogen** (`JUDE_DIR` = Projektstamm):
  Tino will EINEN Jude-Ordner; alter Ort `/media/…/AI-Data/Jude/` aufgelöst.
- **Datei-Austausch etabliert** (`austausch/{an-team,vom-team,freigegeben}`)
  samt GUI-Upload „Dokument an Jude übergeben" und `dokument_zustellen`.
- **Wakeword-Erkennung repariert**: Callback-Ringpuffer statt blockierendem
  Lesen (11.000+ Lauschversuche ohne Treffer, Puffer-Überlauf zerriss die
  Phrase), fehlertoleranter Abgleich, Halluzinations-Filter im Log.
- **Team-Roster + Deutsch-Pflicht + Abnahme-Pflicht in die Prompts**:
  Modell erfand sonst Agentennamen, antwortete englisch und lieferte ohne
  Vorlage ab.
- **Frank (analyst, 31) angelegt**: Content-Scores Aufmerksamkeit/Conversion
  0–100; Clickbait senkt die Wertung (Nurovelle-Maßstab, bewusst gegen die
  Viral-Wortliste aus dem YouTube-Projekt).
- **Executor-Agenten dürfen kein Git**: Ein Agent hatte eigenmächtig
  committet und gepusht (32-MB-Datei); Historie per Force-Push bereinigt,
  Verbot in der Agenten-Definition verankert.

## Früher (Auszug)

- 2026-08-12: Team-Modellkette repariert; Werkzeuge der Mitarbeiter auf den
  Kern gekürzt. Messung: qwen ruft Werkzeuge zuverlässig, Groq-llama nicht.
- 2026-08-03: Modellsystem: dolphin3 unzensiert als Judes Standard, qwen3
  für Werkzeuge; Provider Groq/OpenRouter/DeepSeek über Schlüssel gated.
- 2026-08-02: Umzug von ~/Dokumente/Jarvis auf die NTFS-Datenplatte,
  Umbenennung Jarvis → Jude.

## Aktueller Reparaturauftrag

- Nutzer: lokaler Stand ist maßgeblich; Umsetzung über PR.
- Vor Änderungen GitHub abgeglichen: lokaler Branch hat 10 zusätzliche Commits gegenüber seinem Remote; main ist abweichend, PR 12 ist offen.
- Lokale Quelländerungen werden in einem separaten Arbeitsbereich erhalten. Private Konfiguration und Laufzeitdaten werden nicht in den Reparatur-PR übernommen.
- Fehlende architecture_rules.md mit ausdrücklicher Nutzerfreigabe aus vorhandenen Regeln angelegt.

### Umsetzung und Prüfung

- Desktop- und Hintergrundstarter beaufsichtigen einen eigenen Server-Prozess samt Prozessgruppe. Fensterschließen und GUI-Beenden räumen die Kindprozesse auf. Neustart bleibt innerhalb derselben Beaufsichtigung.
- GUI-Beenden lässt bis zu drei Sekunden für Dienstbereinigung; danach werden verbleibende Worker und Prozesskinder beendet. Ein hängender Auftrag verhindert das Beenden nicht.
- Installiert und per Ollama /api/tags geprüft: dolphin-mistral:7b-v2; das zuvor konfigurierte dolphin3:8b fehlt lokal. Dolphin ist Standard, manuelle Wahl gilt für einen Auftrag; nach dem letzten laufenden Auftrag wird Dolphin erneut geladen.
- Sprachabbruch läuft vor den Chat-/Agent-Sperren. Generationstoken verwerfen wartende und verspätete Sprachantworten. Piper-Synthese ist abbrechbar; ein separater Monitor nimmt während der Ausgabe kurze Stop-Kommandos auf.
- Vollständige isolierte Tests: 249 bestanden. Python-Kompilierung, JavaScript- und Shell-Syntax sowie git diff --check bestanden.
- Echter isolierter FastAPI/Uvicorn-Lauf: Text-Stopp, ausgelieferte GUI-Steuerelemente, Shutdown-Antwort, Prozessende, Ende des Test-Kindprozesses und freier Port geprüft. Externe Hintergrundaufträge und Modelle waren dabei deaktiviert.
- Testressourcen: vorhandene Piper-Modelle und zwei Markenbilder lokal eingebunden; keine dieser Ressourcen und keine Laufzeitdaten werden neu committed.
- Offen: akustischer Hardwaretest. Die Sprachtests verwenden kontrollierte Audio-/STT-Eingaben, nicht die Raumakustik. Es wurde keine zusätzliche Echo-Unterdrückung implementiert.
- Bereitstellung ausschließlich per PR; Original-Arbeitsverzeichnis und installierte Starter bleiben unverändert. Kein Merge und keine Aktivierung vorgenommen.

- Zusätzliche Linux-Prüfung mit eigenem Brave-Headless-Profil: nach Prozessgruppenbereinigung keine zugehörigen Browserprozesse oder Crashpad-Prozesse mehr vorhanden.

- Entwurfs-PR #13 erstellt: https://github.com/d4sd1ng/jude/pull/13. Akustischer Hardwaretest bleibt offen.
